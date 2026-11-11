"""Actual HTTP workflow + PostgreSQL integration checks, using guarded test state."""
import json,os,importlib
from pathlib import Path
from uuid import uuid4
from sqlalchemy import select,func,text
from sqlalchemy.engine import make_url
from werkzeug.test import Client
from werkzeug.wrappers import Response
from apex_runtime.application import create_application
for key in ('DATABASE_URL','SIERRA_LIFE_DATABASE_URL'):
 u=make_url(os.environ[key]);assert u.host in {'localhost','127.0.0.1'} and u.database.endswith('_test')
out=Path(os.environ['APEX_TEST_OUTPUT']);state=json.loads((out/'acceptance-state.json').read_text());data=state['data'];order=state['order']
application=create_application({w:{'TESTING':True,'WTF_CSRF_ENABLED':False,'INTERCOMPANY_AUTODELIVER':False} for w in ('healthcare','life')})
h=application.applications['healthcare'];l=application.applications['life']
from SIERRA_HEALTHCARE.app.extensions import db as hd
from SIERRA_LIFE.app.extensions import db as ld
from SIERRA_HEALTHCARE.app.independent.integration import dispatch_pending as hdeliver
from SIERRA_LIFE.app.independent.integration import dispatch_pending as ldeliver
from SIERRA_LIFE.app.independent.models import IntercompanyMapping,LifeReceiptAcknowledgement
from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrder,PurchaseOrderDispatch,SupplierResponse
from SIERRA_HEALTHCARE.app.modules.inventory.models import InventoryReceipt
from SIERRA_LIFE.app.modules.procurement.models import PurchaseOrder as LifePO,SupplierResponse as LifeResponse
from SIERRA_LIFE.app.modules.procurement.ready_models import ReadyToShipLine,ReadyToShip
from SIERRA_HEALTHCARE.tests.factory_procurement_0119.factory_fixtures import create_po
passed=[]
def done(name):
 passed.append(name);print('PASS',name,flush=True);(out/'workflow-results.json').write_text(json.dumps({'passed':passed,'data':data},default=str,indent=2))
def good(r,code=200):
 assert r.status_code==code,(r.request.path,r.status_code,r.get_data(as_text=True)[:900]);return r
def login(role,life=False):
 c=Client(application,Response);good(c.post('/login',data={'username':data['users'][role]['username'],'password':data['password']},follow_redirects=True))
 if life:good(c.get('/life/auth/start',follow_redirects=True))
 return c
proc=login('procurement');factory=login('factory',True);admin=login('admin',True);warehouse=login('warehouse')
# Grant Life actions through the real Healthcare Admin form, preserving source grants.
import re,html
from werkzeug.datastructures import MultiDict
page=good(admin.get('/admin/workspace-access/permissions?identity_id='+str(data['users']['factory']['id'])))
token=html.unescape(re.search(r'name="permission_token"[^>]*value="([^"]+)"',page.get_data(as_text=True)).group(1))
form=MultiDict([('permission_token',token),('view','factory_order_requests'),('edit','factory_order_requests'),('view','factory_confirmed_orders'),('edit','factory_confirmed_orders')])
good(factory.post('/admin/workspace-access/permissions/save',data=form),403)
good(admin.post('/admin/workspace-access/permissions/save',data=form),302)
good(factory.get('/life/inventory/summary'),403)
done('Healthcare Admin grants Life Factory actions; non-Admin administration and ungranted Life inventory are denied')
order=create_po(h,data,lines=[('sierra_a',100)])
def deliver(workspace,fail=False):
 with (h if workspace=='healthcare' else l).app_context():
  result=(hdeliver if workspace=='healthcare' else ldeliver)(fail_after_apply=fail)
  assert result['failed']>=1 if fail else result['failed']==0,result
  return result
def mapped(identifier):
 with l.app_context():return ld.session.scalar(select(IntercompanyMapping.local_id).where(IntercompanyMapping.table_name=='purchase_orders',IntercompanyMapping.external_id==identifier))
def place(order,fail=False):
 d=good(proc.get(f"/procurement/purchase-orders/{order['id']}/details?context=pending")).json['po']
 good(proc.post(f"/procurement/purchase-orders/{order['id']}/place-order",json={'state_token':d['place_token']}))
 deliver('healthcare',fail)
 if fail:
  before=mapped(order['id']);deliver('healthcare');assert mapped(order['id'])==before
 return mapped(order['id'])
def respond(life_id,qty,mode='initial'):
 family='confirmed-orders' if mode=='revision' else 'order-requests'
 d=good(factory.get(f'/life/factory/{family}/{life_id}?format=json'+('&mode=revision' if mode=='revision' else ''))).json
 if mode=='initial':
  good(factory.post(f'/life/factory/order-requests/{life_id}/decision',json={'action':'ACCEPT','remarks':'Local QA acceptance','request_key':uuid4().hex,'workflow_token':d['order']['workflow_token']}))
  d=good(factory.get(f'/life/factory/order-requests/{life_id}?format=json')).json
 line=d['lines'][0];line.update(responded_qty=str(qty),eta='2026-11-25',remarks='Local QA response')
 payload={'lines':[line],'request_key':uuid4().hex,'remarks':'Local QA response','workflow_token':d['order']['workflow_token']}
 if mode=='revision':payload['response_mode']='revision'
 r=good(factory.post(f'/life/factory/{family}/{life_id}/respond',json=payload))
 deliver('life');return line,r
life_id=place(order,True);data['flow_order']=order;data['flow_life_id']=life_id
done('Actual Healthcare PO placement; lost acknowledgement retry preserves exactly one mapped Factory order')
line,r=respond(life_id,100)
with h.app_context():assert hd.session.scalar(select(SupplierResponse).where(SupplierResponse.purchase_order_id==order['id'])).approved_qty==100
done('Authorized non-Admin Factory user accepts and confirms exact quantity/ETA; Healthcare receives it')
ready_ids=[]
for quantity in (40,60):
 r=good(factory.post(f'/life/factory/confirmed-orders/{life_id}/ready/review',json={'rows':[{'purchase_order_line_id':line['purchase_order_line_id'],'quantity':str(quantity)}],'request_key':uuid4().hex,'ready_date':'2026-11-10','remarks':'Separate ready record'}))
 good(factory.post(f'/life/factory/confirmed-orders/{life_id}/ready/confirm',json={'state_token':r.json['state_token']}))
with l.app_context():
 rows=ld.session.execute(select(ReadyToShipLine.id,ReadyToShip.ready_ref,ReadyToShipLine.staged_qty.label("quantity")).join(ReadyToShip).where(ReadyToShip.purchase_order_id==life_id)).all()
 assert len(rows)==2 and len({r.ready_ref for r in rows})==2,rows
 ready_ids=rows
payload={'rows':[{'ready_line_id':str(row.id),'quantity':str(row.quantity),'batches':[{'batch_number':'QA153-'+str(row.id),'mfg_date':'2026-11-01','exp_date':'2028-11-01','quantity':str(row.quantity)}]} for row in ready_ids], 'request_key':uuid4().hex,'dispatch_date':'2026-11-10','remarks':'Intercompany QA dispatch'}
r=good(factory.post(f'/life/factory/confirmed-orders/{life_id}/ready-dispatch/review',json=payload))
good(factory.post(f'/life/factory/confirmed-orders/{life_id}/ready-dispatch/confirm',json={'state_token':r.json['state_token']}))
deliver('life',True)
with h.app_context():count=hd.session.scalar(select(func.count()).select_from(PurchaseOrderDispatch).where(PurchaseOrderDispatch.purchase_order_id==order['id']))
deliver('life')
with h.app_context():
 assert hd.session.scalar(select(func.count()).select_from(PurchaseOrderDispatch).where(PurchaseOrderDispatch.purchase_order_id==order['id']))==count==1
 assert hd.session.scalar(select(func.count()).select_from(InventoryReceipt).where(InventoryReceipt.purchase_order_id==order['id']))==0
done('Two separate Ready references and batch dispatch; lost acknowledgement creates no duplicate dispatch or early Healthcare stock')
r=good(warehouse.get(f"/warehouse-receipts/local-factory/{order['id']}?format=json"))
(out/'receiving.json').write_text(json.dumps(r.json,indent=2))
lines=[]
for po_line in r.json['lines']:
 for source in po_line['dispatch_options']:
  for batch in source['batches']:
   lines.append({'purchase_order_line_id':po_line.get('purchase_order_line_id',order['line_ids'][0]),'dispatch_line_id':source['id'],'good_qty':str(batch['qty']),'damage_qty':'0','batch':batch['batch_number'],'mfg_date':batch['mfg_date'],'exp_date':batch['exp_date'],'allocations':[]})
payload={'warehouse_id':data['warehouse_id'],'sfda_status':'CLEARED','request_key':uuid4().hex,'lines':lines}
r=good(warehouse.post(f"/warehouse-receipts/local-factory/{order['id']}/receive",json=payload));assert r.json['ok']
deliver('healthcare')
with h.app_context():assert hd.session.scalar(select(func.sum(InventoryReceipt.received_qty)).where(InventoryReceipt.purchase_order_id==order['id']))==100
with l.app_context():assert ld.session.scalar(select(func.sum(LifeReceiptAcknowledgement.good)).where(LifeReceiptAcknowledgement.purchase_order_id==life_id))==100
done('Healthcare physical receipt posts 100 units; Life receives only the receipt acknowledgement')
from SIERRA_HEALTHCARE.app.modules.factory.proposal_models import FactoryQuantityProposal
from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrderShortfall
for qty in (80,120):
 po=create_po(h,data,lines=[('sierra_a',100)]);li=place(po);respond(li,qty)
 with h.app_context():
  proposal=hd.session.scalar(select(FactoryQuantityProposal).where(FactoryQuantityProposal.purchase_order_id==po['id']).order_by(FactoryQuantityProposal.id.desc()))
  assert proposal.status=='PENDING';proposal_id=proposal.id
 p=good(proc.get(f'/procurement/factory-proposals/{proposal_id}?format=json')).json['proposal'];assert p['can_decide']
 decision={'decision':'APPROVE','remarks':'Original requester approves test deviation','request_key':p['request_key'],'state_token':p['state_token']}
 good(admin.post(f'/procurement/factory-proposals/{proposal_id}/decision',json=decision),403)
 good(proc.post(f'/procurement/factory-proposals/{proposal_id}/decision',json=decision));deliver('healthcare')
 with l.app_context():assert ld.session.scalar(select(LifeResponse).where(LifeResponse.purchase_order_id==li)).approved_qty==qty
 if qty==80:
  with h.app_context():assert hd.session.scalar(select(PurchaseOrderShortfall).where(PurchaseOrderShortfall.purchase_order_id==po['id'])).shortfall_qty==20
  respond(li,100,'revision')
  with h.app_context():assert hd.session.scalar(select(PurchaseOrderShortfall).where(PurchaseOrderShortfall.purchase_order_id==po['id'])).shortfall_qty==0
 done(f'{qty}-unit deviation requires original requester approval; Admin cannot approve it')
# Test disconnected Life with a real failed connection; Healthcare stays on its own engine.
url=make_url(os.environ['SIERRA_LIFE_DATABASE_URL']).set(port=1)
offline=create_application({'healthcare':{'TESTING':True,'INTERCOMPANY_AUTODELIVER':False},'life':{'TESTING':True,'INTERCOMPANY_AUTODELIVER':False,'SQLALCHEMY_DATABASE_URI':url}})
cc=Client(offline,Response)
assert cc.get('/life/login').status_code==503
assert cc.get('/login').status_code==200
assert cc.get('/life/login').data.find(b'Retry')>=0
done('Actual Life connection failure returns 503/Retry; Healthcare login remains usable without fallback')
(out/'workflow-state.json').write_text(json.dumps({'data':data,'passed':passed},default=str,indent=2))
print('WORKFLOW COMPLETE',len(passed),flush=True)
