"""A task contains many attachments, each with its own one-file owner and audit trail."""
from dataclasses import dataclass
import uuid

from flask_login import current_user

from .graph import required
from .registry import Owner, db, identity, one, rows
from .settings import connection


@dataclass(frozen=True)
class TaskOwner(Owner):
    cutoff: object = None

    def applies_at_confirmation(self, field, choice):
        return False


def resolve_task(user, pk, team_view, team_edit, *, lock=False):
    # Serialize reservations and final handoffs against the same task row as
    # reassignment. Read membership after acquiring the row, in a new statement.
    if lock:
        required(one(db(), 'SELECT id FROM tasks WHERE id=:pk FOR UPDATE', pk=pk))
    row = one(db(), """SELECT t.task_ref, t.created_by_user_id, t.created_at, t.status,
            a.id relation, a.removed_at
        FROM tasks t LEFT JOIN task_assignments a ON a.task_id=t.id AND a.user_id=:uid
        WHERE t.id=:pk""", pk=pk, uid=user.id)
    required(row)
    creator = row['created_by_user_id'] == user.id
    assigned = bool(row['relation'] and not row['removed_at'])
    full = creator or assigned or team_view(user)
    required(full or row['relation'])
    edit = full and (creator or assigned or team_edit(user))
    return TaskOwner(row['task_ref'], edit, row['created_at'],
                     upload=row['status'] not in ('CLOSED', 'CANCELLED'),
                     cutoff=None if full else row['removed_at'])


def listing(actor, pk=None):
    """Read only local policy for a new task, or policy and the selected task's files."""
    from .service import allow, target, public_file
    owner = target(actor, 'tasks', pk)[1] if pk is not None else TaskOwner('', True)
    state = one(db(), 'SELECT * FROM apex_doc_state WHERE workspace=:w', w=actor.workspace)
    active = connection(actor, state)['active']
    t = one(db(), """SELECT t.id, t.enabled, t.folder, m.base_id, t.policy, m.id AS mid,
            t.title, t.code choice, f.code field
        FROM apex_doc_modules m JOIN apex_doc_fields f ON f.module_id=m.id
        JOIN apex_doc_types t ON t.field_id=f.id
        WHERE m.code='tasks' AND f.code='attachments' AND t.code='file'
            AND m.registered AND f.registered AND t.registered""")
    result = dict(reference=owner.ref, slots=[], active=active, files=[])
    if not t or not allow('view', actor, owner, t['policy']):
        return result
    configured = bool(t['folder'] and t['base_id'])
    policy = t['policy']
    editable = allow('upload', actor, owner, policy)
    result['slots'].append(dict(id=str(t['id']), label=t['title'], field=t['field'],
        choice=t['choice'], enabled=t['enabled'], configured=configured, required=False,
        upload=bool(active and t['enabled'] and configured and editable),
        canUpload=editable, formats=policy['formats'], limit=policy['limit']))
    if pk is None:
        return result
    for row in records(t['mid'], t['id'], pk, owner.cutoff):
        row.update(field=t['field'], choice=t['choice'])
        if row['state'] != 'active' and actor.id != row['actor_id'] and not actor.admin and not row['published_at']:
            continue
        result['files'].append(public_file(actor, row, owner, policy, code='tasks', pk=pk))
    return result


def records(mid, tid, pk, cutoff, fid=None, lock=False):
    filt = ' AND link.published_at <= :cut' if cutoff is not None else ''
    if fid is not None:
        filt += ' AND a.id=:fid'
    return rows(db(), """SELECT a.*, link.published_at, link.id AS attachment_id
        FROM task_attachments link
        JOIN apex_doc_files a ON a.id=link.file_id
        JOIN apex_doc_owners o ON o.id=a.owner_id AND o.record_id=link.id
        WHERE link.task_id=:pk AND o.module_id=:mid AND a.type_id=:tid AND a.live=1"""
        + filt + ' ORDER BY link.id' + (' FOR UPDATE OF a' if lock else ''),
        mid=mid, tid=tid, pk=pk, cut=cutoff, fid=fid)


def file_for(actor, pk, fid, lock):
    from .service import access, target
    _, owner = target(actor, 'tasks', pk, reserve=lock)
    t = one(db(), """SELECT m.id mid, m.kind, t.id, t.policy, f.code field, t.code choice
        FROM apex_doc_modules m JOIN apex_doc_fields f ON f.module_id=m.id
        JOIN apex_doc_types t ON t.field_id=f.id
        WHERE m.code='tasks' AND f.code='attachments' AND t.code='file'"""
        + (' FOR SHARE OF m,f,t' if lock else ''))
    required(t and t['kind']=='task_attachments')
    access('view', actor, owner, t['policy'])
    matches = records(t['mid'], t['id'], pk, owner.cutoff, identity(fid), lock)
    required(matches, 'No accessible attachment for this task.', 404)
    row = matches[0]
    required(row['published_at'] or actor.admin or actor.id == row['actor_id'])
    row.update(policy=t['policy'], kind=t['kind'], field=t['field'], choice=t['choice'],
               document_group='tasks', record_id=pk)
    return owner, row


def linked_name(ref, name, taken, start=1):
    from .service import clean
    stem, ext = name.rsplit('.', 1)
    stem = clean(stem)
    required(stem, 'Choose a valid filename.', 400)
    for i in range(start, start+len(taken)+1):
        suffix = f' ({i})' if i>1 else ''
        candidate = f'{ref} - {stem}{suffix}.{ext}'
        required(len(candidate.encode('utf-16-le'))<=510, 'Choose a shorter filename.', 400)
        if candidate.casefold() not in taken:
            return candidate


def names(pk):
    return {r['name_key'] for r in rows(db(),
        'SELECT name_key FROM task_attachments WHERE task_id=:pk AND name_key IS NOT NULL', pk=pk)}


def reserve(actor, pk, owner, t, service, name, media, size, digest, key):
    """Called under the task lock. Never hold the lock while transferring bytes."""
    from .service import record, now
    old = one(db(), """SELECT a.*, l.task_id, l.id AS attachment_id FROM apex_doc_files a
        JOIN task_attachments l ON l.file_id=a.id WHERE a.request_id=:key FOR UPDATE OF a""", key=key)
    if old:
        required(old['actor_id']==actor.id and old['task_id']==pk and old['type_id']==t['id']
            and old['digest']==digest and old['original']==name and old['media']==media,
            'This upload request belongs to a different file or task.', 409)
        if old['state']=='active':
            db().rollback()
            return None, None, old
        required(old['state'] in ('upload_pending','failed','uploading') and
                 (not old['expires'] or old['expires']<=now()),
                 'This upload is still in progress or already closed. Reopen the task.', 409)
        retry = old['state']!='failed'
        if retry:
            required(old['drive']==service.drive and old['folder']==t['folder'],
                     'The storage destination changed. Ask an administrator to verify the upload.', 409)
            stored = old['stored']
        else:
            stored = linked_name(owner.ref,name,names(pk))
            one(db(), 'UPDATE task_attachments SET name_key=:name WHERE id=:link RETURNING id',
                name=stored.casefold(), link=old['attachment_id'])
        row = one(db(), """UPDATE apex_doc_files SET state='uploading', live=1, detail=NULL,
              lease=:lease, modified=clock_timestamp(), expires=now()+interval '10 minutes',
              drive=:drive, folder=:folder, stored=:stored WHERE id=:id RETURNING *""",
              lease=old['lease'] if retry else uuid.uuid4().hex, drive=service.drive,
              folder=t['folder'], stored=stored, id=old['id'])
        row.update(resuming=retry, claim=row['modified'])
    else:
        stored = linked_name(owner.ref, name, names(pk))
        link = one(db(), """INSERT INTO task_attachments(task_id,name_key)
            VALUES(:pk,:name) RETURNING id""", pk=pk, name=stored.casefold())
        anchor = one(db(), """INSERT INTO apex_doc_owners(module_id,record_id,reference)
            VALUES(:mid,:id,:ref) RETURNING id""", mid=t['mid'], id=link['id'], ref=owner.ref)
        row = one(db(), """INSERT INTO apex_doc_files(owner_id,type_id,live,state,request_id,actor_id,
            started,modified,provider,drive,folder,original,stored,media,bytes,digest,reference,label,lease,expires)
            VALUES(:o,:t,1,'uploading',:key,:actor,now(),clock_timestamp(),'OneDrive',:drive,
            :folder,:name,:stored,:mime,:size,:digest,:ref,:label,:lease,now()+interval '10 minutes')
            ON CONFLICT DO NOTHING RETURNING *""", o=anchor['id'], t=t['id'], key=key, actor=actor.id,
            drive=service.drive, folder=t['folder'], name=name, stored=stored, mime=media, size=size,
            digest=digest, ref=owner.ref, label=t['title'], lease=uuid.uuid4().hex)
        required(row, 'The upload request has already been used.', 409)
        one(db(), 'UPDATE task_attachments SET file_id=:fid WHERE id=:id RETURNING id',
            fid=row['id'], id=link['id'])
        row['claim'] = row['modified']
    row.update(uploader=True, kind='task_attachments', document_group='tasks', record_id=pk, field=t['field'], choice=t['code'])
    record(db(), actor, row, 'upload_retry' if old else 'reserved')
    db().commit()
    return service, t, row


def choose_available(service, row):
    """Never replace a pre-existing file, even one created outside APEX."""
    if not service.named(row['folder'], row['stored']):
        return
    pk = row['record_id']
    occupied = names(pk)
    db().rollback()
    while True:
        service.remaining()
        candidate = linked_name(row['reference'], row['original'], occupied)
        occupied.add(candidate.casefold())
        if service.named(row['folder'], candidate):
            continue
        # No remote work during this short local transaction. Other files
        # selected at the same time may have claimed this suffix meanwhile.
        one(db(), 'SELECT id FROM tasks WHERE id=:pk FOR UPDATE', pk=pk)
        occupied_now = names(pk)
        if candidate.casefold() in occupied_now:
            db().rollback()
            occupied.update(occupied_now)
            continue
        required(one(db(), """UPDATE apex_doc_files SET stored=:stored
            WHERE id=:fid AND modified=:claim AND state='uploading' AND live=1 RETURNING id""",
            fid=row['id'], claim=row['claim'], stored=candidate), 'The upload changed.', 409)
        required(one(db(), """UPDATE task_attachments SET name_key=:name
            WHERE task_id=:pk AND file_id=:fid RETURNING id""", pk=pk, fid=row['id'], name=candidate.casefold()))
        db().commit()
        row['stored'] = candidate
        return


def publish(actor, row, state, release):
    """Publish only on verified completion. A failed transfer never gains a history timestamp."""
    if release:
        required(one(db(), """UPDATE task_attachments SET name_key=NULL
            WHERE file_id=:fid AND task_id=:pk RETURNING id""", fid=row['id'], pk=row['record_id']))
    elif state=='active' and row['state']=='uploading':
        from .service import target, slot
        if row.get('uploader'):
            # Original submission or uploader retry. Check handoff/closure and
            # policy again after the network transfer, before publishing.
            _, _, t = slot(actor,'tasks',row['record_id'],row['type_id'],True)
            required((t['folder'],t['drive'])==(row['folder'],row['drive']),
                     'Storage mapping changed. Ask an administrator to review the upload.',409)
        else:
            # An explicit administrator recovery can finish an older upload.
            target(actor,'tasks',row['record_id'],reserve=True)
        required(one(db(), """UPDATE task_attachments SET published_at=COALESCE(published_at, clock_timestamp())
            WHERE file_id=:fid AND task_id=:pk RETURNING id""", pk=row['record_id'], fid=row['id']))
