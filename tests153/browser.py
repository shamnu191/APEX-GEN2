"""Chromium verification against the one-process WSGI application and real test DBs."""
import os,json,time,threading,importlib
from pathlib import Path
from sqlalchemy.engine import make_url
from werkzeug.serving import make_server
from apex_runtime.application import create_application
from playwright.sync_api import sync_playwright
for key in ('DATABASE_URL','SIERRA_LIFE_DATABASE_URL'):
 u=make_url(os.environ[key]);assert u.host in {'localhost','127.0.0.1'} and u.database.endswith('_test')
out=Path(os.environ['APEX_TEST_OUTPUT']);state=json.loads((out/'workflow-state.json').read_text());data=state['data']
application=create_application({w:{'TESTING':False,'INTERCOMPANY_AUTODELIVER':False} for w in ('healthcare','life')})
server=make_server('127.0.0.1',51653,application,threaded=True);threading.Thread(target=server.serve_forever,daemon=True).start()
base='http://127.0.0.1:51653';results=[];errors=[];http_errors=[]
try:
 with sync_playwright() as p:
  browser=p.chromium.launch(executable_path=os.environ['APEX_TEST_CHROMIUM'],headless=True,args=['--no-sandbox','--disable-dev-shm-usage'])
  context=browser.new_context(viewport={'width':1440,'height':1000});page=context.new_page()
  page.on('pageerror',lambda error:errors.append({'url':page.url,'error':str(error)}))
  page.on('response',lambda r:http_errors.append({'url':r.url,'status':r.status}) if r.status>=500 else None)
  def visit(path):
   start=time.perf_counter();response=page.goto(path if path.startswith('http') else base+path,wait_until='networkidle',timeout=60000)
   record={'path':path.replace(base,''),'final':page.url.replace(base,''),'status':response.status,'milliseconds':round((time.perf_counter()-start)*1000)}
   assert response.status==200,record
   assert page.locator('.content-wrap').count(),record
   assert page.locator('body').get_attribute('data-workspace')==('life' if '/life/' in page.url else 'healthcare'),record
   results.append(record);return record
  page.goto(base+'/login');page.locator('[name=username]').fill(data['users']['admin']['username']);page.locator('[name=password]').fill(data['password'])
  page.locator('[type=submit]').click();page.wait_for_url('**/home/');page.wait_for_load_state('networkidle')
  visit('/inventory/summary');page.evaluate("ApexWorkspaceStorage.session.setItem('isolation-probe','healthcare-only')")
  page.locator('#workspaceProfileButton').click();page.locator('[data-workspace-switch=life]').click();page.locator('#workspaceSwitchConfirm').click()
  page.wait_for_url('**/life/**',timeout=30000);page.wait_for_load_state('networkidle');page.locator('#workspaceTransition').wait_for(state='hidden',timeout=15000)
  assert page.locator('body').get_attribute('data-workspace')=='life'
  assert page.evaluate("ApexWorkspaceStorage.session.getItem('isolation-probe')") is None
  page.evaluate("ApexWorkspaceStorage.session.setItem('isolation-probe','life-only')")
  assert page.locator('.aurora-launcher-item').filter(has_text='Admin').count()==0
  results.append({'test':'Existing switch dialog + Factory animation + central login + isolated browser storage','status':200})
  # Discover actual modules/submodules from the rendered registry, not hardcoded mock pages.
  discovered={}
  for workspace,home in (() if os.getenv('APEX_BROWSER_FOCUS') else (('life','/life/home/'),('healthcare','/home/'))):
   visit(home)
   hubs=page.locator('.aurora-launcher-item').evaluate_all('(xs)=>xs.map(x=>x.href)')
   pages={}
   for hub in hubs:
    visit(hub)
    for item in page.locator('[data-aurora-submodule]').evaluate_all('(xs)=>xs.map(x=>({href:x.href,label:x.innerText}))'):
     pages[item['href']]=item['label']
   discovered[workspace]=pages
   for url,label in pages.items():
    # All registered submodule links are read-only GET views, including create forms.
    # Export/download links are verified separately through response bytes.
    if any(x in url for x in ('.xlsx','.pdf','/logout')):continue
    visit(url)
   print('BROWSER_REGISTRY',workspace,len(pages),flush=True)
  # Return using the original Healthcare animation too.
  visit('/life/inventory/summary');page.locator('#workspaceProfileButton').click();page.locator('[data-workspace-switch=healthcare]').click();page.locator('#workspaceSwitchConfirm').click()
  page.wait_for_url(base+'/home/',timeout=30000);page.wait_for_load_state('networkidle');page.locator('#workspaceTransition').wait_for(state='hidden',timeout=15000)
  assert page.evaluate("ApexWorkspaceStorage.session.getItem('isolation-probe')")=='healthcare-only'
  # Desktop sizes and narrow window; existing shell/table visuals unchanged.
  for width in (1366,1440,1600,1920,820):
   page.set_viewport_size({'width':width,'height':1000});visit('/inventory/item-analysis')
   for theme in ('light','dark'):
    page.evaluate('(v)=>document.documentElement.dataset.theme=v',theme)
    assert page.locator('#apexMainContent h1:visible,#apexMainContent h2:visible').count()>0
    page.screenshot(path=str(out/f'ui-{width}-{theme}.png'),full_page=False)
  page.set_viewport_size({'width':1440,'height':1000})
  visit('/life/factory/confirmed-orders/'+str(data['flow_life_id']));page.screenshot(path=str(out/'life-factory-detail.png'))
  visit('/admin/workspace-access/permissions?identity_id='+str(data['users']['factory']['id']));assert page.locator('[name=permission_token]').count()
  # Same authentic requester/Factory role, no Admin projection.
  context.close();context=browser.new_context(viewport={'width':1440,'height':1000});page=context.new_page()
  page.on('pageerror',lambda error:errors.append({'url':page.url,'error':str(error)}))
  page.goto(base+'/login');page.locator('[name=username]').fill(data['users']['factory']['username']);page.locator('[name=password]').fill(data['password']);page.locator('[type=submit]').click();page.wait_for_url('**/home/')
  visit('/life/auth/start');visit('/life/factory/order-requests');visit('/life/factory/confirmed-orders');visit('/life/factory/confirmed-orders/'+str(data['flow_life_id']))
  page.screenshot(path=str(out/'nonadmin-factory.png'))
  browser.close()
finally:
 server.shutdown()
 (out/('browser-focus-results.json' if os.getenv('APEX_BROWSER_FOCUS') else 'browser-results.json')).write_text(json.dumps({'routes':results,'js_errors':errors,'http_errors':http_errors},indent=2))
print('BROWSER',len(results),'JS_ERRORS',errors,'HTTP_ERRORS',http_errors,flush=True)
assert not errors and not http_errors
