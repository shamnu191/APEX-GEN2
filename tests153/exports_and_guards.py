"""Guarded real Excel/PDF endpoints, schema constraints and database rejection tests."""
import os,json,io,sys,importlib
from pathlib import Path
from sqlalchemy import text,select,func
from sqlalchemy.engine import make_url
from werkzeug.test import Client
from werkzeug.wrappers import Response
from openpyxl import load_workbook
from apex_runtime.application import create_application
from apex_runtime.database import status,preview,apply
for key in ('DATABASE_URL','SIERRA_LIFE_DATABASE_URL'):
 u=make_url(os.environ[key]);assert u.host in {'localhost','127.0.0.1'} and u.database.endswith('_test') and not u.query
out=Path(os.environ['APEX_TEST_OUTPUT']);data=json.loads((out/'workflow-state.json').read_text())['data']
application=create_application({w:{'TESTING':True,'WTF_CSRF_ENABLED':False,'INTERCOMPANY_AUTODELIVER':False} for w in ('healthcare','life')})
c=Client(application,Response)
r=c.post('/login',data={'username':data['users']['admin']['username'],'password':data['password']},follow_redirects=True);assert r.status_code==200
assert c.get('/life/auth/start',follow_redirects=True).status_code==200
passed=[];files=[]
def done(s):passed.append(s);print('PASS',s,flush=True)
for workspace,prefix in (('healthcare',''),('life','/life')):
 for path in ('/inventory/summary.xlsx','/inventory/item-analysis.xlsx','/inventory/movements.xlsx','/inventory/export.xlsx','/inventory/template.xlsx'):
  r=c.get(prefix+path);assert r.status_code==200,(prefix+path,r.status_code,r.data[:200])
  wb=load_workbook(io.BytesIO(r.data),read_only=True,data_only=True)
  cells=[tuple(row) for ws in wb for row in ws.values]
  assert cells
  files.append({'workspace':workspace,'path':prefix+path,'worksheets':wb.sheetnames,'rows':len(cells),'bytes':len(r.data)})
  if path=='/inventory/export.xlsx':
   textcells=str(cells)
   if workspace=='healthcare':assert 'QA153' in textcells
   else:assert 'QA153' not in textcells,'Healthcare stock appeared in Life export'
 done(workspace+' inventory summary/analysis/movement exports, active-stock export and upload template parse as real XLSX files')
# Existing PO PDF and preserved Factory PO document use their actual routes.
for path in (f"/procurement/purchase-orders/{data['flow_order']['id']}/pdf",f"/life/factory/order-requests/{data['flow_life_id']}/purchase-order.pdf"):
 r=c.get(path);assert r.status_code==200 and r.data.startswith(b'%PDF'),(path,r.status_code)
 files.append({'path':path,'bytes':len(r.data)})
done('Healthcare and Life PO PDF endpoints generate valid PDF documents')
constraints={}
for workspace,app in application.applications.items():
 with app.app_context():
  db=app.extensions['sqlalchemy']
  with db.engine.connect() as conn:
   broken=conn.scalar(text("SELECT count(*) FROM pg_constraint c JOIN pg_namespace n ON n.oid=c.connamespace WHERE n.nspname='public' AND c.contype IN ('f','c') AND NOT c.convalidated"))
   assert broken==0,(workspace,broken)
   foreign=conn.scalar(text("SELECT count(*) FROM pg_constraint c JOIN pg_namespace n ON n.oid=c.connamespace WHERE n.nspname='public' AND c.contype='f'"))
   constraints[workspace]={'validated_foreign_keys':foreign,'unvalidated_constraints':broken}
  assert db.engine.pool.size()==2 and db.engine.pool._max_overflow==1
  assert status(workspace,app)['schema_ready']
done('Both migration lineages current; all FK/check constraints validated; pools bounded independently')
# Fail closed on opposite configured database and malformed previews.
original=os.environ['SIERRA_LIFE_DATABASE_URL']
try:
 os.environ['SIERRA_LIFE_DATABASE_URL']=os.environ['DATABASE_URL']
 try:create_application();raise AssertionError('Identical targets accepted')
 except RuntimeError:pass
finally:os.environ['SIERRA_LIFE_DATABASE_URL']=original
file=out/'guard-schema-review.json'
if file.exists():file.unlink()
manifest=preview('life',file)
try:apply('healthcare',file,manifest['sha256'],make_url(os.environ['SIERRA_LIFE_DATABASE_URL']).database);raise AssertionError('Opposite target preview accepted')
except ValueError:pass
try:apply('life',file,'invalid',make_url(os.environ['SIERRA_LIFE_DATABASE_URL']).database);raise AssertionError('Invalid confirmation accepted')
except ValueError:pass
try:apply('life',file,manifest['sha256'],'wrong_database');raise AssertionError('Wrong expected DB accepted')
except ValueError:pass
done('Same-database configuration, opposite-workspace manifest, invalid digest and wrong expected database are rejected')
# Pool sessions clean up when requests finish.
for app in application.applications.values():
 with app.app_context():assert app.extensions['sqlalchemy'].engine.pool.checkedout()==0
(out/'exports-results.json').write_text(json.dumps({'passed':passed,'files':files,'constraints':constraints},indent=2))
print('EXPORTS/GUARDS COMPLETE',len(passed),flush=True)
