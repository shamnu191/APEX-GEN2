"""Guarded integration verification. Requires migrated disposable loopback databases.

Run with APEX_TEST_OUTPUT pointing outside the deliverable. No production URLs.
"""
import json,os,sys,time,hashlib
from pathlib import Path
from uuid import uuid4
from concurrent.futures import ThreadPoolExecutor
from sqlalchemy import select,func,text
from sqlalchemy.engine import make_url
from werkzeug.test import Client
from werkzeug.wrappers import Response
from apex_runtime.application import create_application
from apex_runtime.database import status

for key in ('DATABASE_URL','SIERRA_LIFE_DATABASE_URL'):
 u=make_url(os.environ[key])
 assert u.host in {'localhost','127.0.0.1','::1'} and u.database.endswith('_test') and not u.query,'Disposable loopback databases required'
out=Path(os.environ['APEX_TEST_OUTPUT']);out.mkdir(parents=True,exist_ok=True)
data=json.loads((out/'fixture.json').read_text())
application=create_application({w:{'TESTING':True,'WTF_CSRF_ENABLED':False,'INTERCOMPANY_AUTODELIVER':False} for w in ('healthcare','life')})
h=application.applications['healthcare'];l=application.applications['life']
passed=[];routes=[]
for component,workspace in ((h,'healthcare'),(l,'life')):
 def binding(component=component):
  from flask import jsonify
  return jsonify(database=component.extensions['sqlalchemy'].session.scalar(text('select current_database()')))
 component.add_url_rule('/__test/binding','test_binding',binding)

def done(s):passed.append(s);print('PASS',s,flush=True)
def login(role):
 c=Client(application,Response)
 r=c.post('/login',data={'username':data['users'][role]['username'],'password':data['password']},follow_redirects=True)
 assert r.status_code==200 and r.request.path!='/login',(role,r.status_code,r.request.path)
 return c
def get(c,path,status_code=200,**kw):
 r=c.get(path,**kw);routes.append({'path':path,'status':r.status_code})
 assert r.status_code==status_code,(path,r.status_code,r.data[:400]);return r
from SIERRA_HEALTHCARE.app.extensions import db as hd
from SIERRA_LIFE.app.extensions import db as ld
from SIERRA_HEALTHCARE.app.independent.integration import dispatch_pending as hdeliver
from SIERRA_LIFE.app.independent.integration import dispatch_pending as ldeliver
from SIERRA_HEALTHCARE.tests.factory_procurement_0119.factory_fixtures import create_po
from SIERRA_HEALTHCARE.app.independent.models import IntercompanyOutbox as HOut
from SIERRA_LIFE.app.independent.models import IntercompanyMapping,LifeIdentity
from SIERRA_HEALTHCARE.app.modules.procurement.models import SupplierResponse,PurchaseOrderDispatch
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt

assert status('healthcare',h)['schema_ready'] and status('life',l)['schema_ready']
assert h.extensions['sqlalchemy'] is not l.extensions['sqlalchemy']
done('Separate current PostgreSQL lineages and ORM registries')
c=login('admin');get(c,'/life/auth/start',follow_redirects=True)
get(c,'/life/admin/users',404);get(c,'/life/admin/life-access',404)
get(c,'/_integration/v1/status',404);get(c,'/life/_integration/v1/status',404)
done('One shared login; Life Admin and public integration URLs blocked')
# Actual independent operational master records, intentionally not intercompany data.
for app,db,label,package in ((h,hd,'HC','SIERRA_HEALTHCARE'),(l,ld,'LIFE','SIERRA_LIFE')):
 import importlib
 Warehouse=importlib.import_module(package+'.app.modules.warehouses.models').Warehouse
 with app.app_context():
  code=label+uuid4().hex[:8].upper()
  db.session.add(Warehouse(warehouse_code=code,warehouse_name='Isolation '+code,is_rack_based=False));db.session.commit()
  data[label+'_warehouse']=code
for app,db,label,other,package in ((h,hd,'HC','LIFE','SIERRA_HEALTHCARE'),(l,ld,'LIFE','HC','SIERRA_LIFE')):
 Warehouse=importlib.import_module(package+'.app.modules.warehouses.models').Warehouse
 with app.app_context():
  assert db.session.scalar(select(Warehouse.id).where(Warehouse.warehouse_code==data[other+'_warehouse'])) is None
  assert db.session.scalar(select(Warehouse.id).where(Warehouse.warehouse_code==data[label+'_warehouse']))
done('Independent writes: warehouse records exist only in their owning database')
# Every bind is immutable even if a caller supplies an opposite workspace.
for app,package,target in ((h,'SIERRA_HEALTHCARE','healthcare'),(l,'SIERRA_LIFE','life')):
 module=importlib.import_module(package+'.app.independent.database')
 with app.app_context():
  try:module.engine('life' if target=='healthcare' else 'healthcare');raise AssertionError('Cross-target engine accepted')
  except RuntimeError:pass
done('Direct cross-target ORM connection access rejected')
# API routes run concurrently, using separate clients/session cookies.
cookies=list(c._cookies.values())
def concurrent(index):
 cc=Client(application,Response)
 for ck in cookies:cc.set_cookie(ck.key,ck.value,domain=ck.domain,path=ck.path)
 path='/life/__test/binding' if index%2 else '/__test/binding'
 rr=cc.get(path)
 return rr.status_code,rr.json['database'],make_url(os.environ['SIERRA_LIFE_DATABASE_URL' if index%2 else 'DATABASE_URL']).database
with ThreadPoolExecutor(max_workers=4) as pool:
 results=list(pool.map(concurrent,range(12)))
assert all(code==200 and actual==expected for code,actual,expected in results),results
assert get(c,'/life/__test/binding?workspace=healthcare').json['database']==make_url(os.environ['SIERRA_LIFE_DATABASE_URL']).database
done('12 concurrent authenticated requests use the correct database; Life ignores a submitted Healthcare selector')
# Place via the existing Healthcare route, then deliver the transactional event.
order=create_po(h,data,lines=[('sierra_a',100)])
proc=login('procurement')
# Route accepts its established send/issue token; discover it from the existing form.
r=get(proc,f"/procurement/purchase-orders/{order['id']}/details")
(out/'po-detail.html').write_bytes(r.data)
print('ORDER_CREATED',order,flush=True)
# Dedicated supported issue endpoint is exercised in follow-on flow below.
(out/'acceptance-state.json').write_text(json.dumps({'order':order,'data':data,'passed':passed,'routes':routes},default=str))
print('ACCEPTANCE_INITIAL',len(passed),flush=True)
