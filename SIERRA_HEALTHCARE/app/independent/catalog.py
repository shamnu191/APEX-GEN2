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
from apex_runtime.product_supplier import CATALOG_SUPPLIER_PATTERN


def enqueue_page(size=100):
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
                   s.name ILIKE :pattern AS eligible
            FROM factory_catalog_changes c
            LEFT JOIN items i ON i.id=c.item_id
            LEFT JOIN suppliers s ON s.id=i.supplier_id
            WHERE (c.pending OR c.signed_refresh) ORDER BY c.id LIMIT :size FOR UPDATE OF c SKIP LOCKED
        """), {'pattern':CATALOG_SUPPLIER_PATTERN, 'size':max(1,min(int(size),250))}).all()
        if not rows:
            return 0
        records = []
        published = []
        for row in rows:
            if row.eligible:
                if row.factory_order_uom not in {'H87','XPK','XCT','XBX'}:
                    raise ValueError('Check the signed factory order unit for this Healthcare item.')
                records.append(dict(id=str(row.source_id), code=row.item_code, name=row.item_name,
                                    unit=row.factory_order_uom, active=bool(row.is_active),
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
            event=dict(protocol='catalog-v1',catalog_version=3,event_id=str(uuid4()),source='healthcare',
                       destination='life',source_instance=source,destination_instance=peer,
                       stream=stream,revision=revision,records=records)
            session.add(IntercompanyOutbox(event_id=event['event_id'],stream=stream,
                revision=revision,destination='life',payload=event,signature=sign(event)))
        session.execute(text("""UPDATE factory_catalog_changes SET pending=false, signed_refresh=false,
            published=(id=ANY(CAST(:published AS bigint[]))) WHERE id=ANY(CAST(:ids AS bigint[]))"""),
            dict(ids=[r.id for r in rows],published=published))
        session.commit()
        return len(records)


def enqueue_raw(size=80):
    with new_session('healthcare') as session:
        rows=session.execute(text("""
            SELECT cu.name AS custom_name,c.id,i.id AS source_id,i.item_code,i.item_name,i.stock_uom,i.is_active,
                   t.raw_material,i.supplier_id,s.name,s.email,s.is_active AS enabled
            FROM raw_catalog_changes c JOIN items i ON i.id=c.item_id
            LEFT JOIN stock_custom_units cu ON cu.code=i.stock_uom
            LEFT JOIN item_types t ON t.id=i.item_type_id JOIN suppliers s ON s.id=i.supplier_id
            ORDER BY c.id LIMIT :size FOR UPDATE OF c SKIP LOCKED
        """),dict(size=min(size,100))).all()
        if not rows:
            return 0
        records=[dict(id=str(r.source_id),code=r.item_code,name=r.item_name,unit=r.stock_uom,
                      active=r.is_active,eligible=bool(r.raw_material),supplier=str(r.supplier_id),
                      company=r.name,custom=r.custom_name,email=r.email,enabled=r.enabled) if r.raw_material else
                 dict(id=str(r.source_id),eligible=False) for r in rows]
        # Keep the v4 envelope. Attest only to the exact source item's reviewed
        # corrections, including when several dirty updates have coalesced.
        from ..modules.items.excel_units import label_history
        proof = label_history(session, [r.source_id for r in rows if r.raw_material])
        for record in records:
            target, old = proof.get(int(record['id']), (None, None))
            if old and target == record.get('unit'):
                record['corrected_labels'] = old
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
            event=dict(protocol='catalog-v1',catalog_version=4,event_id=str(uuid4()),source='healthcare',
                       destination='life',source_instance=source,destination_instance=peer,
                       stream=stream,revision=revision,records=records)
            session.add(IntercompanyOutbox(event_id=event['event_id'],stream=stream,
                revision=revision,destination='life',payload=event,signature=sign(event)))
        session.execute(text("DELETE FROM raw_catalog_changes WHERE id=ANY(:ids)"),dict(ids=[r.id for r in rows]))
        session.commit()
        return len(records)
