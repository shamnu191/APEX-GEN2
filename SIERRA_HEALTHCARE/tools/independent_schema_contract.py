"""Read-only Healthcare integration schema contract for local startup/rehearsal."""
import sqlalchemy as sa
TABLES={
 'apex_database_identity':{'id':'BIGINT','workspace':'VARCHAR(16)','instance_id':'UUID'},
 'intercompany_inbox':{'id':'BIGINT','source_instance':'VARCHAR(36)','event_id':'VARCHAR(36)','stream':'VARCHAR(160)','revision':'BIGINT','payload_sha256':'VARCHAR(64)','received_at':'TIMESTAMP WITH TIME ZONE'},
 'intercompany_outbox':{'id':'BIGINT','event_id':'VARCHAR(36)','stream':'VARCHAR(160)','revision':'BIGINT','destination':'VARCHAR(16)','payload':'JSONB','signature':'VARCHAR(64)','created_at':'TIMESTAMP WITH TIME ZONE','acknowledged_at':'TIMESTAMP WITH TIME ZONE','attempts':'INTEGER','last_error':'TEXT'},
 'intercompany_mappings':{'id':'BIGINT','origin_instance':'VARCHAR(36)','table_name':'VARCHAR(96)','external_id':'BIGINT','local_id':'BIGINT'},
 'intercompany_streams':{'key':'VARCHAR(160)','revision':'BIGINT'},
 'intercompany_peers':{'workspace':'VARCHAR(16)','instance_id':'VARCHAR(36)','paired_at':'TIMESTAMP WITH TIME ZONE'},
}
def check(connection,revision,applied):
 inspector=sa.inspect(connection);existing=set(inspector.get_table_names());problems=[]
 names={'20261107_0147_intercompany':set(TABLES)-{'intercompany_peers'},'20261107_0147_peer':{'intercompany_peers'},'20261107_0147_queue':set()}[revision]
 if not applied:
  return ['Future independent integration table exists: '+n for n in names & existing]
 for name in names:
  if name not in existing:problems.append('Missing integration table: '+name);continue
  cols={c['name']:c for c in inspector.get_columns(name)}
  for col,kind in TABLES[name].items():
   if col not in cols or not (isinstance(cols[col]['type'], sa.DateTime) and cols[col]['type'].timezone if kind=='TIMESTAMP WITH TIME ZONE' else str(cols[col]['type']).upper()==kind):problems.append('Missing/wrong integration column: '+name+'.'+col)
  if name not in {'intercompany_streams','intercompany_peers','apex_database_identity'} and not cols.get('id',{}).get('identity'):problems.append('Missing BIGINT identity: '+name)
 if revision=='20261107_0147_intercompany' and not problems:
  if connection.scalar(sa.text('select workspace from apex_database_identity where id=1'))!='healthcare':problems.append('Expected Healthcare database identity.')
  for name,keys in [('intercompany_inbox',('event_id',)),('intercompany_inbox',('source_instance','stream','revision')),('intercompany_outbox',('event_id',)),('intercompany_outbox',('stream','revision')),('intercompany_mappings',('origin_instance','table_name','external_id')),('intercompany_mappings',('table_name','local_id'))]:
   if not any(tuple(u['column_names'])==keys for u in inspector.get_unique_constraints(name)):problems.append('Missing integration uniqueness: '+name+str(keys))
 if revision=='20261107_0147_queue':
  indexes=inspector.get_indexes('intercompany_outbox') if 'intercompany_outbox' in existing else []
  idx=next((x for x in indexes if x['name']=='ix_intercompany_pending_delivery'),{})
  if idx.get('column_names')!=['attempts','id'] or 'acknowledged_at IS NULL' not in str(idx.get('dialect_options',{})):problems.append('Missing pending-delivery partial index.')
 return problems
