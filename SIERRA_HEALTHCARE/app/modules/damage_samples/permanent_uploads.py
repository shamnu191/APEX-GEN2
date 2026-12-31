"""Each photo or file has its own permanent, action-scoped owner."""
from dataclasses import dataclass
from functools import partial
from flask import abort
from sqlalchemy import select
from apex_runtime.documents.registry import Field, Module, Owner, one
from ...extensions import db


@dataclass(frozen=True)
class Proof(Owner):
    field: str = ''
    business_ref: str | None = None

    def permits_type(self, field, choice):
        return self.field == field and choice == 'file'


def describe(row, edit, reference=None):
    prefix = 'DMG' if row['field']=='proof' else 'DST'
    return Proof(f"{prefix}-EV-{row['id']}", bool(edit), row.get('posted_at') or row['created_at'],
                 field=row['field'], business_ref=reference)


def resolve(user, pk, *, reserve=False):
    from . import services
    from .shelf import authorized_record
    if reserve:
        from ...core.workspaces import invalidate_access_state
        invalidate_access_state(user.id)
    grant=services.grants(user)
    if not grant['view']:
        abort(403)
    proof=one(db.session, '''SELECT p.*,e.created_at AS posted_at FROM shelf_proofs p
        LEFT JOIN damage_shelf_events e ON e.id=p.event_id WHERE p.id=:pk''' +
              (' FOR SHARE OF p' if reserve else ''),pk=pk)
    if not proof:
        abort(404)
    if proof['event_id'] is None and proof['actor_id'] != user.id and not user.is_admin:
        abort(403)
    if proof['record_id'] is not None:
        record=authorized_record(user,proof['record_id'],edit=False)
        if record.item_id!=proof['item_id'] or record.receipt_id!=proof['receipt_id'] or record.kind!='DAMAGE':
            abort(404)
        reference=record.reference
    else:
        # A staged file has no shelf record yet. Recheck the actual source
        # in the user's current scope, including restricted warehouse access.
        from ..stock_adjustment import services as stock
        from .services import Item, Receipt, Warehouse
        query=(select(Item.item_ref).join(Receipt, Receipt.item_id==Item.id)
               .where(Item.id==proof['item_id'], Receipt.id==proof['receipt_id'],
                      stock.active_item(user) if reserve else stock.item_scope(user)))
        if reserve:
            query=query.where(stock.receipt_scope())
        if getattr(user,'warehouse_ids',None) is not None:
            query=query.where(stock.candidate_positions().where(Warehouse.id.in_(user.warehouse_ids)).exists())
        reference=db.session.scalar(query)
        if not reference:
            abort(403)
    return describe(proof, grant['edit'],reference)


DOCUMENTS=(Module('shelf','Damage and Samples','shelf_proofs',resolve,
    (Field('proof','Damage Proof'),Field('destruction','Destruction Form')),
    action='Verify during posting',resolve_for_reservation=partial(resolve,reserve=True)),)
