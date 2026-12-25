"""Optional, record-bound Item Master files."""
from flask import abort
from sqlalchemy import select
from apex_runtime.documents.registry import Field, Module, Owner
from ...core.security import module_permissions
from ...core.delivery_cost_access import item_cost_visibility_predicate
from ...extensions import db
from .models import Item


def product(user, pk):
    perms = module_permissions(user, 'items')
    if not perms.view:
        abort(403)
    row = db.session.scalar(select(Item).where(Item.id == pk, item_cost_visibility_predicate(user)))
    if not row:
        abort(404)
    return Owner(row.item_ref, perms.edit, row.created_at)


DOCUMENTS = (Module('products', 'Item Master', 'items', product, (
    Field('photo','Product Photo'), Field('label','Product Label'), Field('sfda','Product SFDA'))),)
