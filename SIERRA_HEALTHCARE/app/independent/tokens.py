"""Business previews cannot be replayed in another workspace/database.

Healthcare's existing key is preserved. Session/login and OAuth signatures stay
shared; only Life business-action tokens receive a distinct signing domain.
"""
import hashlib
import hmac
from flask import current_app
from .database import target


def business_signing_key():
    secret = current_app.config.get('SECRET_KEY')
    if target() != 'life' or not secret: return secret
    raw = secret if isinstance(secret, bytes) else str(secret).encode()
    # Database URL never leaves the server; only a one-way keyed derivation is used.
    identity = str(current_app.config.get('SIERRA_LIFE_DATABASE_URL', ''))
    return hmac.new(raw, ('apex-life-business-0148:' + identity).encode(), hashlib.sha256).digest()
