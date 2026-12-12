"""Retired Life actors are business history, never shared login principals.

Only references on mirrored Healthcare-owned rows that the Healthcare order
receiver already refuses to create/update may cross without a login identity.
Writable Factory history still requires a separately reviewed reconciliation.
"""
from sqlalchemy import text
from apex_runtime.identity_binding import IdentityConflict

# This mirrors the existing Healthcare receiver's immutable/read-only branch.
# Quantity decisions are a special writable exception; never classify them here.
def mirrored_reference_tables(order_tables, masters):
    return (set(order_tables) | set(masters)) - {'users', 'factory_quantity_decisions'}


def classify_references(references, order_tables, masters):
    allowed = mirrored_reference_tables(order_tables, masters)
    return ([r for r in references if r['table'] in allowed],
            [r for r in references if r['table'] not in allowed])


def archive_for_outbound(conn, graph, instance, origins):
    """No additional SQL on ordinary graphs; one indexed batch for retired actors."""
    retired = {uid: row for uid, row in graph.get('users', {}).items()
               if str(row.get('username') or '').startswith('retired-identity:')}
    if not retired:
        return {}
    rows = conn.execute(text('''SELECT r.user_id, r.former_shared_id, r.operation_id,
        o.operation_key FROM life_retired_actors r
        JOIN life_identity_repair_operations o ON o.id=r.operation_id
        WHERE r.user_id=ANY(:ids)'''), {'ids':sorted(retired)}).mappings()
    archived = {int(r['user_id']): dict(r) for r in rows}
    for uid,row in retired.items():
        if (uid not in archived or row.get('username') != 'retired-identity:'+str(uid)
                or row.get('is_active') or row.get('is_admin') or row.get('email') is not None
                or row.get('access_status') != 'BLOCKED'
                or origins.get(('users',uid),(instance,uid)) != (instance,uid)):
            raise IdentityConflict('A retired Life actor is not consistent with its reviewed historical receipt. No order identity was reassigned.')
    return {uid:{'historical_life_actor':{'operation_key':r['operation_key'],
                'life_user_id':str(uid)}} for uid,r in archived.items()}


def historical_only_keys(envelope, by_key, local_instance, peer, order_tables, masters, tables, fk_target):
    """Authenticate-by-envelope, validate-by-schema; never resolve these as users.

    The caller has already verified the signed envelope, destination and peer.
    Every referenced row must remain in the receiver's existing mirror-only
    branch. A marker on a writable row stops the event instead of guessing a FK.
    """
    from uuid import UUID
    keys=set()
    for key,row in by_key.items():
        fields=row.get('fields',{})
        if key[1]!='users' or not isinstance(fields,dict) or 'historical_life_actor' not in fields:
            continue
        marker=fields['historical_life_actor']
        try:
            valid=(envelope.get('source')=='life' and envelope.get('destination')=='healthcare'
                   and local_instance!=peer and key[0]==peer and key[2]>0
                   and row.get('source_local_id')==key[2] and set(fields)=={'historical_life_actor'}
                   and isinstance(marker,dict) and set(marker)=={'operation_key','life_user_id'}
                   and marker['life_user_id']==str(key[2])
                   and str(UUID(marker['operation_key']))==marker['operation_key'])
        except (ValueError,TypeError,AttributeError,KeyError):
            valid=False
        if not valid:
            raise IdentityConflict('Invalid historical Life actor marker in signed order event.')
        keys.add(key)
    if not keys:
        return keys
    allowed=mirrored_reference_tables(order_tables,masters)
    referenced=set()
    for key,row in by_key.items():
        for column,value in row.get('fields',{}).items():
            if not isinstance(value,dict) or 'reference' not in value:
                continue
            ref=value['reference']
            if not isinstance(ref,(list,tuple)) or len(ref)!=3:
                continue  # original resolver validates other references
            try: target=(ref[1],ref[0],int(ref[2]))
            except (TypeError,ValueError): continue
            if target not in keys:
                continue
            table=tables.get(key[1])
            if (key[1] not in allowed or table is None or column not in table.c
                    or fk_target(table.c[column])!='users'):
                raise IdentityConflict('Historical Life actor is referenced by writable intercompany data. Review the original record; no actor was reassigned.')
            referenced.add(target)
    if referenced!=keys:
        raise IdentityConflict('A historical Life actor is not a referenced mirror dependency.')
    return keys


def inbound_identity_history(conn, identity_ids):
    """One small control-table query replaces the earlier fence-only lookup.

    Old attribution must remain visible even when a new snapshot names a
    different actor. The archive contains only reviewed retired identities,
    not business rows. No per-line queries or remote identity requests.
    """
    rows=conn.execute(text('''SELECT healthcare_identity_id AS shared_id,NULL::bigint AS actor_id
        FROM life_identity_repair_fences WHERE healthcare_identity_id=ANY(:ids)
        UNION ALL SELECT former_shared_id,user_id FROM life_retired_actors'''),{'ids':identity_ids}).all()
    return ({int(shared) for shared,actor in rows if actor is None},
            {int(actor):int(shared) for shared,actor in rows if actor is not None})


def preserve_mirror_actor(existing, column, reference, peer, retired, table_name, order_tables, masters):
    """A reused numeric shared ID must not overwrite an old local actor FK.

    No change to other actor fields or the normal order resolver. Immutable
    attribution on these mirrored rows stays with the original actor even if
    the remote snapshot's creator/requester field changes. Updated_by may move
    to a different, genuinely identified current actor as before.
    """
    if existing is None or table_name not in mirrored_reference_tables(order_tables,masters):
        return False
    prior=existing.get(column)
    if prior not in retired:
        return False
    if reference is None:
        return True  # an absent source actor is not authority to erase local history
    parent, origin, external=reference
    return parent=='users' and origin==peer and (column in {'created_by','requester_id','requested_by'}
            or int(external)==retired[prior])
