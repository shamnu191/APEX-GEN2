import os
from datetime import timedelta

from dotenv import load_dotenv

# Root APEX entry point loads the one deployment environment before imports.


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
    from apex_runtime.configuration import normalize_postgres_url
    return normalize_postgres_url(name, value).render_as_string(hide_password=False)


class Config:
    SECRET_KEY = os.getenv("SECRET_KEY", "")
    if len(SECRET_KEY) < 16:
        raise RuntimeError("SECRET_KEY is required and must be at least 16 characters.")

    SQLALCHEMY_DATABASE_URI = _validated_postgres_url("DATABASE_URL", os.getenv("DATABASE_URL"))
    SIERRA_LIFE_DATABASE_URL = ""  # No Life database credential in Healthcare runtime.
    APPLICATION_WORKSPACE = 'healthcare'
    SESSION_COOKIE_NAME = "apex_healthcare_session"
    REMEMBER_COOKIE_NAME = "apex_healthcare_remember"
    HEALTHCARE_BASE_URL = os.getenv("HEALTHCARE_BASE_URL", "http://127.0.0.1:5000").rstrip("/")
    LIFE_BASE_URL = os.getenv("LIFE_BASE_URL", "http://127.0.0.1:5001").rstrip("/")
    FEDERATION_SERVICE_KEY = os.getenv("FEDERATION_SERVICE_KEY", "")
    INTERCOMPANY_AUTODELIVER = _bool("INTERCOMPANY_AUTODELIVER", True)
    INTERCOMPANY_SIGNING_KEY = os.getenv("INTERCOMPANY_SIGNING_KEY", "")
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ENGINE_OPTIONS = {
        "pool_size": _int("DB_POOL_SIZE", 10, 1),
        "max_overflow": _int("DB_MAX_OVERFLOW", 20, 0),
        "pool_timeout": _int("DB_POOL_TIMEOUT", 30, 1),
        "pool_recycle": _int("DB_POOL_RECYCLE", 1800, 1),
        "pool_pre_ping": _bool("DB_POOL_PRE_PING", True),
    }
    # 0163 Guarantee Letter: original official PDF supplies artwork and its seal.
    # Never derive legal identity from the workspace title or invent a company seal.
    GUARANTEE_COMPANY_NAME = os.getenv("GUARANTEE_COMPANY_NAME", "Alasgmary Trading Company").strip()
    GUARANTEE_WORDING = os.getenv("GUARANTEE_WORDING", "We ({company_name}) would like to confirm that we guarantee to replace any expired and slow-moving item as per below details.").strip()
    GUARANTEE_CONTACT = os.getenv("GUARANTEE_CONTACT", "").strip()
    GUARANTEE_SIGNATORY = os.getenv("GUARANTEE_SIGNATORY", "").strip()
    GUARANTEE_DESIGNATION = os.getenv("GUARANTEE_DESIGNATION", "").strip()
    GUARANTEE_LOGO_PATH = os.getenv("GUARANTEE_LOGO_PATH", "").strip()
    GUARANTEE_STAMP_PATH = os.getenv("GUARANTEE_STAMP_PATH", "").strip()
    GUARANTEE_SIGNATURE_PATH = os.getenv("GUARANTEE_SIGNATURE_PATH", "").strip()
    GUARANTEE_FONT_PATH = os.getenv("GUARANTEE_FONT_PATH", "").strip()
    GUARANTEE_BOLD_FONT_PATH = os.getenv("GUARANTEE_BOLD_FONT_PATH", "").strip()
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
    PERMANENT_SESSION_LIFETIME = timedelta(days=365)
    SESSION_REFRESH_EACH_REQUEST = False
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
    SQLALCHEMY_DATABASE_URI = _validated_postgres_url("TEST_DATABASE_URL", os.getenv("TEST_DATABASE_URL") or Config.SQLALCHEMY_DATABASE_URI)
    WTF_CSRF_ENABLED = False
    SESSION_COOKIE_SECURE = False
