"""Clone disposable test history, then transition to another empty test Life DB.

Requires PostgreSQL CREATEDB privileges, loopback and *_test names. Never uses
production data; creates NEW databases and never drops or overwrites databases.
"""
import os,json,sys,subprocess,hashlib
from pathlib import Path
from uuid import uuid4
from sqlalchemy import create_engine,text,select,func
from sqlalchemy.engine import make_url
for key in ('DATABASE_URL','SIERRA_LIFE_DATABASE_URL'):
 u=make_url(os.environ[key]);assert u.host in {'localhost','127.0.0.1'} and u.database.endswith('_test') and not u.query
out=Path(os.environ['APEX_TEST_OUTPUT']);os.chdir(Path(__file__).resolve().parents[1])
source=make_url(os.environ['DATABASE_URL']);suffix=uuid4().hex[:6]
hname='apex153_history_'+suffix+'_hc_test';lname='apex153_history_'+suffix+'_life_test'
admin=create_engine(source.set(database='postgres'),isolation_level='AUTOCOMMIT')
with admin.connect() as c:
 c.exec_driver_sql('CREATE DATABASE "'+hname+'" TEMPLATE "'+source.database+'"')
 c.exec_driver_sql('CREATE DATABASE "'+lname+'"')
admin.dispose()
hurl=source.set(database=hname);lurl=source.set(database=lname)
os.environ['DATABASE_URL']=hurl.render_as_string(hide_password=False)
os.environ['SIERRA_LIFE_DATABASE_URL']=lurl.render_as_string(hide_password=False)
engine=create_engine(hurl)
with engine.begin() as c:
 # This cloned fixture represents the legacy, pre-integration database. Keep all
 # operational rows, Factory confirmations, batches, dispatches and receipts.
 for table in ('intercompany_outbox','intercompany_inbox','intercompany_streams','intercompany_mappings','intercompany_peers'):
  c.exec_driver_sql('DELETE FROM '+table)
 c.execute(text('UPDATE apex_database_identity SET instance_id=:id'),{'id':str(uuid4())})
engine.dispose()
review=out/('history-life-schema-'+suffix+'.json')
subprocess.run([sys.executable,'tools/database.py','life','preview','--file',str(review)],check=True,stdout=subprocess.DEVNULL)
manifest=json.loads(review.read_text())
subprocess.run([sys.executable,'tools/database.py','life','apply','--file',str(review),'--confirm',manifest['sha256'],'--expected-database',lname],check=True,stdout=subprocess.DEVNULL)
from apex_runtime.application import create_application
from apex_runtime.transition_support import coordinator,new_session
from apex_runtime.transition import build_plan,apply_plan,verify_and_finish,TransitionError
from SIERRA_HEALTHCARE.app.core.models import AuditEvent, User
from SIERRA_HEALTHCARE.app.modules.tasks.models import Task,TaskMessage
from SIERRA_HEALTHCARE.app.modules.notifications.models import Notification
from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrder
from SIERRA_LIFE.app.independent.models import LifeFactoryCutover
application=create_application({w:{'TESTING':True,'INTERCOMPANY_AUTODELIVER':False} for w in ('healthcare','life')})
# Read-only fingerprints of every source operational table, excluding transport
# nonce/peer/audit append tables that explicitly record the controlled transition.
excluded={'alembic_version','apex_database_identity','intercompany_outbox','intercompany_inbox','intercompany_streams','intercompany_mappings','intercompany_peers','federation_nonces','audit_events'}
def fingerprint():
 with new_session('healthcare') as s:
  names=s.scalars(text("SELECT tablename FROM pg_tables WHERE schemaname='public'"))
  return {n:tuple(s.execute(text('SELECT count(*),md5(coalesce(string_agg(md5(row_to_json(t)::text),\'\' order by md5(row_to_json(t)::text)),\'\')) FROM '+s.bind.dialect.identifier_preparer.quote(n)+' t')).one()) for n in names if n not in excluded}
with coordinator(application):
 # Exercise communication history on this NEW disposable clone, including a
 # generic task which must remain only in Healthcare rather than be guessed.
 with new_session('healthcare') as s:
  actor=s.scalar(select(User.id).order_by(User.id).limit(1))
  po_id=s.scalar(select(PurchaseOrder.id).order_by(PurchaseOrder.id).limit(1))
  task=Task(task_ref='QA153-FACTORY-'+suffix,creation_token=uuid4().hex,
   title='Synthetic Factory follow-up',description='Preserve this linked task thread.',
   created_by_user_id=actor,assigned_to_user_id=actor)
  generic=Task(task_ref='QA153-GENERIC-'+suffix,creation_token=uuid4().hex,
   title='Synthetic generic task',description='No reliable Factory ownership.',
   created_by_user_id=actor,assigned_to_user_id=actor)
  s.add_all([task,generic]);s.flush()
  msg=TaskMessage(task_id=task.id,sender_user_id=actor,client_token=uuid4().hex,
   message_text='Synthetic historical Factory reply.')
  s.add(msg);s.flush()
  s.add(Notification(recipient_user_id=actor,notification_type='PROCUREMENT_ACTION',
   title='Synthetic Factory follow-up',message='Reviewed Factory task history',category='PROCUREMENT',
   source_type='PURCHASE_ORDER',source_id=po_id,target_action='factory_confirmed_order',
   task_id=task.id,task_message_id=msg.id,event_key='qa153-history-'+suffix))
  s.commit();linked_task_id=task.id;generic_task_id=generic.id
 before=fingerprint();plan=build_plan();counts=plan['plan']['record_counts']
 assert counts.get('purchase_order_dispatches',0)>0 and counts.get('supplier_responses',0)>0 and counts.get('ready_to_ship',0)>0,counts
 assert counts.get('factory_quantity_proposals',0)>0,counts
 assert plan['plan']['history']['counts']['audit_events']>0
 assert plan['plan']['history']['counts']['task_assignments']>0
 assert plan['plan']['history']['counts']['task_messages']>0
 assert linked_task_id in {r['id'] for r in plan['plan']['history']['records']['tasks']}
 assert generic_task_id not in {r['id'] for r in plan['plan']['history']['records']['tasks']}
 # Reject a real stale manifest, not a forged digest. Restore the fixture value afterwards.
 identifier=plan['plan']['orders'][0]['healthcare_po_id']
 with new_session('healthcare') as s:
  po=s.get(PurchaseOrder,identifier);old=po.planned_etd
  from datetime import date
  po.planned_etd=date(2027,1,1);s.commit()
 try:apply_plan(plan,plan['plan']['digest']);raise AssertionError('Stale plan accepted')
 except TransitionError:pass
 with new_session('healthcare') as s:s.get(PurchaseOrder,identifier).planned_etd=old;s.commit()
 plan=build_plan();before=fingerprint()
 result=apply_plan(plan,plan['plan']['digest'])
 assert result['factory_cutover']=='verified'
 assert verify_and_finish(plan)['verified_counts']==result['verified_counts']
 assert fingerprint()==before,'Source business/history changed during transition'
 with new_session('life') as s:
  assert s.get(LifeFactoryCutover,1)
  assert s.scalar(text('SELECT count(*) FROM inventory_receipts'))==0
  assert s.scalar(text("SELECT count(*) FROM users WHERE password_hash NOT LIKE '!external-identity%'"))==0
  archived=s.scalar(text("SELECT count(*) FROM audit_events WHERE module='factory_transition_history'"))
  assert archived==sum(plan['plan']['history']['counts'].values())
 again=build_plan();assert not again['plan']['orders']
 result.update({'source_tables_unchanged':len(before),'source_rows_unchanged':sum(row[0] for row in before.values()),'history_archive_rows':archived,'history_counts':plan['plan']['history']['counts'],'linked_task_thread_preserved':True,'generic_task_not_copied':True,'stale_plan_blocked':True,'repeat_verification':True,'stock_copied':False,'passwords_copied':False,'fixture_databases':[hname,lname]})
 (out/'history-results.json').write_text(json.dumps(result,indent=2));print(json.dumps(result,indent=2),flush=True)
