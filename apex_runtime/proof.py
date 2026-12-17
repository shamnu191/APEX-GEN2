"""A transactional, database-bound receipt for forward-compatible schemas.

The initial 0343–0345 window is pinned in both applications. For later
expansions PostgreSQL commits the new version and an authenticated ancestry
receipt together. The existing Alembic table keeps any operator comment.
No extra database objects, deployment secrets, polling or web writes.
"""
import base64
from hashlib import sha256
import hmac
import json
import os
import re
from psycopg import sql

from .evolution import BASE, INVENTORY, KNOWN, plan

PREFIX = 'APEX-SCHEMA-V1 '
VERSION = {'healthcare':'alembic_version','life':'alembic_version_life'}


def _auth(row, encoded):
    from .database import migration_profile
    secret = os.environ.get('SECRET_KEY','')
    if len(secret)<16:
        raise ValueError('Existing signing key required for expansion verification.')
    key = hmac.digest(secret.encode(),b'apex-db-expansion-v1',sha256)
    context = [row.workspace, migration_profile(row.workspace), row.dbname, row.identity,
               row.peer, KNOWN[row.workspace][-1], row.heads, encoded]
    return hmac.new(key,json.dumps(context,separators=(',',':')).encode(),sha256).hexdigest()


def _verified(row, local):
    try:
        tail = (row.evidence or '').splitlines()[-1]
        if not tail.startswith(PREFIX):
            return False
        encoded, signature = tail[len(PREFIX):].split('.')
        if not hmac.compare_digest(signature,_auth(row,encoded)):
            return False
        entries = json.loads(base64.b64decode(encoded,validate=True))
        return (entries and entries[-1][0]==row.heads[0] and entries[:len(local)]==local
                and all(re.fullmatch('[A-Za-z0-9_]{1,32}',rev) and re.fullmatch('[a-f0-9]{64}',digest)
                        for rev,digest in entries)
                and len({e[0] for e in entries})==len(entries))
    except (ValueError,TypeError,IndexError,UnicodeError,KeyError):
        return False


def publish(connection, row):
    """Only invoked by the locked upgrade, after checking the actual new objects."""
    head = row.heads[0]
    if head in KNOWN[row.workspace]:
        return
    entries = list(plan(row.workspace)[2].items())
    entries = entries[:[rev for rev,_ in entries].index(head)+1]
    encoded = base64.b64encode(json.dumps(entries,separators=(',',':')).encode()).decode()
    note = row.evidence or ''
    if note.startswith(PREFIX) or '\n'+PREFIX in note:
        lines = note.split('\n')
        if not lines[-1].startswith(PREFIX) or any(v.startswith(PREFIX) for v in lines[:-1]):
            raise ValueError('Ambiguous deployment metadata. Preserve the existing comment.')
        note = '\n'.join(lines[:-1])
    note = (note + '\n' if note else '') + PREFIX + encoded + '.' + _auth(row,encoded)
    if not connection.in_transaction():
        raise RuntimeError('Expansion evidence must commit with the revision.')
    # A COMMENT utility command needs a driver-quoted SQL literal. Never embed
    # a credential or pass arbitrary identifiers through query formatting.
    cursor = connection.connection.driver_connection.cursor()
    with cursor:
        cursor.execute(sql.SQL('COMMENT ON TABLE public.{} IS {}').format(
            sql.Identifier(VERSION[row.workspace]),sql.Literal(note)))


def accepts(workspace, row, *, allow_pending=False, signing=False):
    """One snapshot for web readiness, preflight, rollback and postchecks."""
    if (not row or row.workspace != workspace or not row.base_ok or not row.heads
            or len(row.heads)!=1 or not row.exclusive_history):
        return False
    rev = row.heads[0]
    chain, _, fingerprints = plan(workspace)
    known = KNOWN[workspace]
    if rev in chain and rev != chain[-1] and not allow_pending:
        return False
    if rev == BASE[workspace] and row.prior_ok:
        return False
    if workspace=='healthcare' and rev in known[:2] and row.new_ok:
        return False
    if rev != BASE[workspace] and not row.prior_ok:
        return False
    if rev not in (BASE[workspace],INVENTORY[workspace]) and not row.new_ok:
        return False
    if rev in known:
        return True
    # Never admit a new label on shape alone. Confirm the local ancestor
    # prefix, including source hashes, for both exact and newer schemas.
    entries = [[key,value] for key,value in fingerprints.items()]
    if rev in fingerprints:
        entries = entries[:list(fingerprints).index(rev)+1]
    if set(row.missing_expansions).intersection(key for key,_ in entries):
        return False
    if signing:
        return rev in fingerprints
    return bool(_verified(row,entries))

