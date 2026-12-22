"""One signed, short-lived review bound to the editor, item and proposed label."""
import hmac
import json
from hashlib import sha256

from flask import current_app
from itsdangerous import BadSignature, URLSafeTimedSerializer
from sqlalchemy import text

from ...extensions import db
from ...core.models import User
from . import excel_units as units
from .services import (ItemValidationError, _require_factory_editor, _require_cost_item_editor,
                       validate_custom_name)


def _seal(values):
    secret = current_app.secret_key
    key = secret if isinstance(secret, bytes) else secret.encode()
    return hmac.new(key, json.dumps(values, sort_keys=True, default=str).encode(), sha256).hexdigest()


def revision(item):
    return _seal(['items.0363', item.id, item.item_ref, item.updated_at, item.item_code, item.nupco_code,
                  item.item_name, item.item_type_id, item.supplier_id, item.is_active, item.product_image_path,
                  item.factory_order_uom, item.stock_uom, item.stock_confirmed])


def check_version(item, original):
    if not isinstance(original, str) or not hmac.compare_digest(original.encode(), revision(item).encode()):
        raise ItemValidationError('This item has changed or the editor is out of date. Reopen it for a fresh review.')


def resolve(value):
    value = str(value or '').strip()
    custom = dict(db.session.execute(text("SELECT code,name FROM stock_custom_units")).all())
    if value.startswith('CUSTOM:'):
        name = validate_custom_name(value)
        match = next((key for key,n in custom.items() if n.casefold() == name.casefold()), None)
        code = match or ('CUSTOM:' + name)
        custom[code] = name
    else:
        try:
            code = units.resolve_stock(value, custom)
        except ValueError as exc:
            raise ItemValidationError(str(exc)) from None
    return code, custom


def review(item, actor_id, proposed, version, *, token=None, commit=False):
    _require_factory_editor(actor_id)
    _require_cost_item_editor(actor_id, item.item_name)
    check_version(item, version)
    code, custom = resolve(proposed)
    if not code or code == item.stock_uom:
        raise ItemValidationError('Select a different Stock UOM.')
    actor = db.session.get(User, actor_id)
    usage = units.impact({item.id: item.stock_uom}, lock=commit)[item.id]
    scope = units.visible_scope(actor)
    _, summary = units.review_unit(item, code, usage, custom, scope)
    before = units.display(item.stock_uom, custom)
    after = units.display(code, custom)
    signed = URLSafeTimedSerializer(current_app.secret_key, salt='items.stock.entry.0363')
    fingerprint = _seal([actor_id, version, code, before, after, usage, scope, summary, units.CONFIRM])
    if commit:
        try:
            saved = signed.loads(token, max_age=900) if isinstance(token, str) and token else ''
        except BadSignature:
            saved = ''
        if not isinstance(saved, str) or not hmac.compare_digest(saved, fingerprint):
            raise ItemValidationError('The Stock UOM review expired or linked records changed. Review the correction again.')
        return code, usage

    return dict(token=signed.dumps(fingerprint), item=f'{item.item_code} · {item.item_name}',
                before=before, after=after, summary=summary)
