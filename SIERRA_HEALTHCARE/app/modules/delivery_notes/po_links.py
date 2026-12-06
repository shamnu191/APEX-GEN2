"""Canonical active PO-link revision scope used by DN queries and validation."""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from sqlalchemy import and_


@dataclass(frozen=True)
class PORevisionScope:
    excluded_ids: frozenset = frozenset()
    physical_credits: dict = field(default_factory=dict)
    planned_credits: dict = field(default_factory=dict)
    target_credits: dict = field(default_factory=dict)


_scope = ContextVar('delivery_note_po_revision_scope', default=PORevisionScope())


def current_scope():
    return _scope.get()


def active_predicate(model=None, *, include_excluded=False):
    if model is None:
        from .models import DeliveryNotePOLink
        model = DeliveryNotePOLink
    conditions = [model.revoked_correction_id.is_(None)]
    if not include_excluded and current_scope().excluded_ids:
        conditions.append(model.id.not_in(current_scope().excluded_ids))
    return and_(*conditions)


@contextmanager
def correcting(link_id, *, physical_credits=None, planned_credits=None, target_credits=None):
    """Trusted exact-link credits, never supplied by browser form values."""
    token = _scope.set(PORevisionScope(frozenset((int(link_id),)), physical_credits or {}, planned_credits or {},target_credits or {}))
    try:
        yield current_scope()
    finally:
        _scope.reset(token)
