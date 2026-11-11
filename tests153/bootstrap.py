"""Create synthetic data ONLY in a freshly migrated pair of empty test databases."""
import json,os
from pathlib import Path
from sqlalchemy import event,select,func
from sqlalchemy.engine import make_url
from apex_runtime.application import create_application
from apex_runtime.transition_support import coordinator
from apex_runtime.transition import build_plan,apply_plan
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.independent.database import IsolatedSession
from SIERRA_HEALTHCARE.app.core.models import User
from SIERRA_HEALTHCARE.tests.factory_procurement_0119.factory_fixtures import seed_fixture,create_po
for key in ('DATABASE_URL','SIERRA_LIFE_DATABASE_URL'):
 u=make_url(os.environ[key]);assert u.host in {'localhost','127.0.0.1'} and u.database.endswith('_test') and not u.query
out=Path(os.environ['APEX_TEST_OUTPUT']);out.mkdir(parents=True,exist_ok=True)
assert not (out/'fixture.json').exists(),'Use a fresh fixture directory and fresh test databases.'
application=create_application({w:{'TESTING':True,'WTF_CSRF_ENABLED':False,'INTERCOMPANY_AUTODELIVER':False} for w in ('healthcare','life')})
for app in application.applications.values():
 with app.app_context():assert app.extensions['sqlalchemy'].session.execute(__import__('sqlalchemy').text('SELECT count(*) FROM users')).scalar_one()==0,'Fresh synthetic databases required'
h=application.applications['healthcare']
def legacy(session):session.info['integration_suppress']=True
# Simulate the PRE-integration legacy state, only in a guarded empty test pair.
event.listen(IsolatedSession,'before_commit',legacy,insert=True)
try:
 data=seed_fixture(h,prefix='QA153')
 data['order']=create_po(h,data,lines=[('sierra_a',100)],placed=True)
 with h.app_context():
  from SIERRA_HEALTHCARE.app.modules.factory.lifecycle import ensure_factory_request
  from SIERRA_HEALTHCARE.app.modules.procurement.models import PurchaseOrder
  ensure_factory_request(db.session.get(PurchaseOrder,data['order']['id']),data['users']['procurement']['id']);db.session.commit()
finally:event.remove(IsolatedSession,'before_commit',legacy)
with coordinator(application):
 plan=build_plan();result=apply_plan(plan,plan['plan']['digest']);assert result['factory_cutover']=='verified'
(out/'fixture.json').write_text(json.dumps(data));print('Synthetic test fixture ready.')
