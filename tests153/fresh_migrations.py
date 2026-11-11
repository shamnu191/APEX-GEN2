"""Fresh-schema and production-entry smoke test on NEW disposable local DBs.

Requires CREATEDB; never drops, resets, migrates or writes the input databases.
"""
import json,os,socket,subprocess,sys,time,urllib.request
from pathlib import Path
from uuid import uuid4
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url

for key in ('DATABASE_URL','SIERRA_LIFE_DATABASE_URL'):
 u=make_url(os.environ[key])
 assert u.host in {'localhost','127.0.0.1'} and u.database.endswith('_test') and not u.query
root=Path(__file__).resolve().parents[1];os.chdir(root)
out=Path(os.environ['APEX_TEST_OUTPUT'])/('fresh-'+uuid4().hex[:8]);out.mkdir(parents=True)
source=make_url(os.environ['DATABASE_URL']);suffix=uuid4().hex[:8]
names={w:'apex153_fresh_'+suffix+'_'+w+'_test' for w in ('healthcare','life')}
engine=create_engine(source.set(database='postgres'),isolation_level='AUTOCOMMIT')
with engine.connect() as conn:
 for name in names.values():conn.exec_driver_sql('CREATE DATABASE "'+name+'"')
engine.dispose()
for workspace,key in (('healthcare','DATABASE_URL'),('life','SIERRA_LIFE_DATABASE_URL')):
 os.environ[key]=source.set(database=names[workspace]).render_as_string(hide_password=False)
os.environ['APEX_TEST_OUTPUT']=str(out)
results={}
for workspace in names:
 review=out/(workspace+'-schema.json')
 subprocess.run([sys.executable,'tools/database.py',workspace,'preview','--file',str(review)],check=True,stdout=subprocess.DEVNULL)
 manifest=json.loads(review.read_text());assert manifest['review']['pending']
 subprocess.run([sys.executable,'tools/database.py',workspace,'apply','--file',str(review),
  '--confirm',manifest['sha256'],'--expected-database',names[workspace]],check=True,stdout=subprocess.DEVNULL)
 checked=subprocess.check_output([sys.executable,'tools/database.py',workspace,'verify'],text=True)
 results[workspace]=json.loads(checked);assert results[workspace]['schema_ready']
 print('PASS fresh full migrations:',workspace,flush=True)
subprocess.run([sys.executable,'-m','tests153.bootstrap'],check=True)
print('PASS packaged bootstrap and reviewed Factory cutover on fresh pair',flush=True)
with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
with (out/'gunicorn.log').open('w') as log:
 process=subprocess.Popen([sys.executable,'-m','gunicorn','--config','gunicorn.conf.py',
  '--bind',f'127.0.0.1:{port}','run:app'],stdout=log,stderr=log)
 try:
  deadline=time.monotonic()+45
  while True:
   assert process.poll() is None,'Gunicorn failed; inspect local test log'
   try:
    with urllib.request.urlopen(f'http://127.0.0.1:{port}/healthz',timeout=2) as response:
     assert response.status==200;break
   except OSError:
    if time.monotonic()>deadline:raise
    time.sleep(.2)
  for path in ('/login','/life/auth/start'):
   with urllib.request.urlopen(f'http://127.0.0.1:{port}'+path,timeout=15) as response:
    assert response.status==200
  print('PASS single Gunicorn entry point, Healthcare login and Life central-auth redirect',flush=True)
 finally:
  process.terminate()
  try:process.wait(timeout=10)
  except subprocess.TimeoutExpired:process.kill();process.wait()
result={'fresh_migrations':{w:{'database':r['database'],'heads':r['revisions'],'ready':r['schema_ready']} for w,r in results.items()},
 'bootstrap_and_cutover':True,'single_gunicorn_entry':True}
(out.parent/'fresh-results.json').write_text(json.dumps(result,indent=2))
