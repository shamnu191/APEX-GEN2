"""Bounded, transactional Sierra-product changes for the existing signed outbox.

The statement triggers keep a durable dirty bit in the same transaction as
every import or edit. There is no destination connection or remote I/O here.
Each SKU carries its own authenticated selling unit. Package quantities
are never derived from labels or from another item on the same order.
"""
from uuid import uuid4

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert

from .database import database_identity, new_session, target
from .integration import sign
from .models import IntercompanyOutbox, IntercompanyPeer, IntercompanyStream
from ..core.delivery_cost_access import is_delivery_cost_label
from ..modules.procurement.local_routing import is_sierra_supplier


def enqueue_page(size=250):
    """A concurrent worker may skip this page. Its IDs cannot be lost.

    A writer interleaving with this transaction re-dirties the item after the
    queue lock is released. Marking rows clean and signing the outbox payload
    commit together. This action never marks an outbox event delivered.
    """
    if target() != 'healthcare':
        raise ValueError('Only Healthcare can publish the shared product catalog.')
    with new_session('healthcare') as session:
        rows = session.execute(text("""
            SELECT c.id, c.source_id, c.published, i.item_code, i.item_name, i.is_active, i.factory_order_uom,
                   s.id AS supplier_id, s.name, s.identity_key, s.email,
                   s.is_active AS supplier_active
            FROM factory_catalog_changes c
            LEFT JOIN items i ON i.id=c.item_id
            LEFT JOIN suppliers s ON s.id=i.supplier_id
            WHERE c.pending ORDER BY c.id LIMIT :size FOR UPDATE OF c SKIP LOCKED
        """), {'size':max(1,min(int(size),250))}).all()
        if not rows:
            return 0
        records = []
        suppliers = {}
        published = []
        for row in rows:
            if (row.supplier_id and is_sierra_supplier(row)
                    and not is_delivery_cost_label(row.item_name)):
                if row.factory_order_uom not in {'H87','XPK','XCT','XBX'}:
                    raise ValueError('Check the signed factory order unit for this Healthcare item.')
                sid = str(row.supplier_id)
                suppliers[sid] = dict(name=row.name, key=row.identity_key, email=row.email)
                records.append(dict(id=str(row.source_id), code=row.item_code, name=row.item_name,
                                    unit=row.factory_order_uom, supplier=sid, active=bool(row.is_active and row.supplier_active),
                                    eligible=True))
                published.append(row.id)
            elif row.published:
                # A withdrawal is identity-only. No details of out-of-scope
                # suppliers or internal service items may cross the boundary.
                records.append(dict(id=str(row.source_id), eligible=False))
        if records:
            conn=session.connection()
            peer=conn.scalar(select(IntercompanyPeer.instance_id).where(
                IntercompanyPeer.workspace=='life').with_for_update(read=True))
            if not peer:
                return 0
            source=database_identity(conn,'healthcare')
            if source==peer:
                raise ValueError('Check the Healthcare and Life database pairing.')
            stream=f'{source}:finished-products'
            seq=IntercompanyStream.__table__
            revision=conn.scalar(insert(seq).values(key=stream,revision=1).on_conflict_do_update(
                index_elements=['key'],set_={'revision':seq.c.revision+1}).returning(seq.c.revision))
            event=dict(protocol='catalog-v1',event_id=str(uuid4()),source='healthcare',
                       destination='life',source_instance=source,destination_instance=peer,
                       stream=stream,revision=revision,records=records,suppliers=suppliers)
            session.add(IntercompanyOutbox(event_id=event['event_id'],stream=stream,
                revision=revision,destination='life',payload=event,signature=sign(event)))
        session.execute(text("""UPDATE factory_catalog_changes SET pending=false,
            published=(id=ANY(CAST(:published AS bigint[]))) WHERE id=ANY(CAST(:ids AS bigint[]))"""),
            dict(ids=[r.id for r in rows],published=published))
        session.commit()
        return len(records)

