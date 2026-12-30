"""Optional post-delivery proof. File ownership survives later amendments."""
from dataclasses import dataclass
from functools import partial
from flask import abort
from apex_runtime.documents.registry import Module, Owner, Field
from ...core.security import module_permissions
from ...extensions import db


@dataclass(frozen=True)
class NoteOwner(Owner):
    delivered: bool = False

    def permits_upload(self, field, choice):
        return self.delivered and field == 'proof'

    def applies_at_confirmation(self, field, choice):
        return False

    def filename_rule(self, field, choice):
        return lambda pk, reference, option: [reference, 'Proof']


def resolve(user, pk, *, reserve=False):
    from .models import DeliveryNote as Note
    from .queries import status_projection
    from .services import visible_statement
    if reserve:
        # Uploading can outlive the request's initial permission snapshot.
        from ...core.workspaces import invalidate_access_state
        from ...core.models import User
        invalidate_access_state(user.id)
        user = db.session.get(User, user.id, populate_existing=True)
        if not user:
            abort(403)
    rights = module_permissions(user, 'delivery_notes')
    if not rights.view:
        abort(403)
    if reserve:
        # Take the note lock before the status query so that a waiting upload sees
        # an amendment or return committed by the previous holder of the lock.
        db.session.execute(visible_statement(user, note_ids=[pk]).with_only_columns(Note.id)
            .where(Note.id==pk).with_for_update(read=True,of=Note))
    status = status_projection([pk])
    row = db.session.execute(visible_statement(user, note_ids=[pk])
        .join(status,status.c.note_id==Note.id).where(Note.id==pk, ~Note.note_ref.startswith('CV-'))
        .with_only_columns(Note.note_ref, Note.created_at, status.c.delivery_status)).one_or_none()
    if row is None:
        abort(404)
    return NoteOwner(row.note_ref, rights.edit, row.created_at, delivered=row.delivery_status=='DELIVERED')


DOCUMENTS = (Module('delivery_notes','Delivery Notes','delivery_notes',resolve,
    (Field('proof','Delivery Note Proof'),),action='Optional after delivery',
    resolve_for_reservation=partial(resolve,reserve=True)),)


def detail_metadata(user, note, delivery_status):
    """Reuse the scoped note and its computed status in the selected detail response.

    Only metadata is embedded. Every operation still resolves the note independently.
    """
    from apex_runtime.documents import service, settings
    from ...core.workspaces import access_state
    access = access_state(user)
    rights = module_permissions(user, 'delivery_notes')
    if (not rights.view or not access.get('active') or not access.get('healthcare')
            or not user.is_active or note.note_ref.startswith('CV-')):
        return {'slots': []}
    rows = service._slot_rows('delivery_notes', [note.id])
    if delivery_status != 'DELIVERED' and not any(row['id'] for row in rows):
        return {'slots': []}
    actor = settings.Actor('healthcare', int(user.id), bool(access.get('admin')))
    state = service.one(service.db(), 'SELECT * FROM apex_doc_state WHERE workspace=:w', w=actor.workspace)
    owner = NoteOwner(note.note_ref, rights.edit, note.created_at, delivered=delivery_status=='DELIVERED')
    return service._listing(actor, 'delivery_notes', note.id, DOCUMENTS[0], owner,
                            service.connection(actor, state), rows, False)
