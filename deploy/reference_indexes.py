"""Online, retryable reference indexes. Called only by the paired PRE_DEPLOY job."""
from apex_runtime.quick_jump.catalog import sources
from hashlib import sha256


# Only reverse paths lacking a leading key in 0354 need an additional index.
SHARED = {
    'inbound_receipts': ('dispatch_id','purchase_order_id'),
    'operations_batch_allocations': ('consumed_transfer_out_id',),
    'stock_adjustment_requests': ('receipt_id',),
    'warehouse_stock_holding_lines': ('inventory_receipt_id',),
}
HEALTHCARE = {
    'auto_allocation_draft_lines': ('operations_entry_id',),
    'celiac_note_events': ('transfer_id',),
    'celiac_notes': ('order_id',),
    'damage_sample_lines': ('receipt_id',),
    'delivery_notes': ('source_booking_header_id',),
    'delivery_requests': ('celiac_note_id',),
    'expired_returns': ('operations_order_id',),
    'invoice_line_workflows': ('asn_booking_id',),
    'invoice_workflows': ('asn_booking_id',),
    'transfer_outs': ('source_record_id',),
}
LIFE = {'flow_delivery_request': ('batch_id',)}


def definitions(workspace):
    if workspace == 'healthcare':
        from apex_runtime.stock_keys import NAME_SQL
        # Name is a filter, never a substitute for a permanent posting key.
        expr = NAME_SQL.format(field="item_name")
        statement = f'ON public.items USING btree (({expr}))'
        yield 'apx_stock_name_'+sha256(statement.encode()).hexdigest()[:12], 'items', 'btree', statement
    for table,fields in (SHARED | (LIFE if workspace=='life' else HEALTHCARE)).items():
        for col in fields:
            statement=f'ON public.{table} USING btree ({col})'
            name='apx_jump_join_'+sha256(statement.encode()).hexdigest()[:16]
            yield name,table,'btree',statement
    for field in sources(workspace):
        method='btree' if len(field.fields)==1 else 'gin'
        statement=f'ON public.{field.table} USING {method} (({field.expression()}))'
        name=field.index+'_'+sha256(statement.encode()).hexdigest()[:10]
        yield name, field.table, method, statement


def prepare(session, workspace):
    # The coordinator connections already own both advisory locks. Keep all
    # data changes and Alembic histories independent. No user strings in DDL.
    assert session.autocommit
    wanted=list(definitions(workspace))
    state={n:(table,method,ok,unique) for n,table,method,ok,unique in session.execute("""
      SELECT idx.relname,rel.relname,am.amname,i.indisvalid AND i.indisready,i.indisunique
      FROM pg_index i JOIN pg_class idx ON idx.oid=i.indexrelid
      JOIN pg_class rel ON rel.oid=i.indrelid JOIN pg_am am ON am.oid=idx.relam
      WHERE idx.relnamespace='public'::regnamespace AND idx.relname=ANY(%s)
    """,([n for n,*_ in wanted],))}
    built=0
    session.execute("SET lock_timeout='4s'")
    session.execute("SET statement_timeout='150s'")
    try:
        for name,table,method,statement in wanted:
            if name in state:
                old_table, old_method, valid, unique=state[name]
                if (table,method,False)!=(old_table,old_method,unique):
                    raise RuntimeError('Reference index name collision')
                if valid:
                    continue
                # PostgreSQL can leave an invalid artifact after a cancelled
                # concurrent build. Only remove this exact private index.
                session.execute('DROP INDEX CONCURRENTLY public.'+name)
            session.execute(f'CREATE INDEX CONCURRENTLY {name} {statement}')
            built+=1
    finally:
        session.execute("RESET statement_timeout")
        session.execute("RESET lock_timeout")
    return dict(built=built,verified=len(wanted))

