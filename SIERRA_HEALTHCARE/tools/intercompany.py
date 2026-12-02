"""Review peer identities, pair once, or deliver this application's durable outbox."""
import sys,json,hashlib,argparse
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from SIERRA_HEALTHCARE.app import create_app
from SIERRA_HEALTHCARE.app.extensions import db
from SIERRA_HEALTHCARE.app.independent.database import target,local_status,verify_pair
from SIERRA_HEALTHCARE.app.independent.models import IntercompanyPeer
from SIERRA_HEALTHCARE.app.federation.transport import remote_call,origin
p=argparse.ArgumentParser(description=__doc__);p.add_argument('command',choices=['status','pair-plan','pair-apply','deliver']);p.add_argument('--file');p.add_argument('--confirm');p.add_argument('--limit',type=int,default=50);a=p.parse_args();app=create_app()
def digest(value):return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':')).encode()).hexdigest()
with app.app_context():
    if a.command=='status':print(json.dumps(verify_pair(),indent=2))
    elif a.command=='deliver':
        from SIERRA_HEALTHCARE.app.independent.integration import dispatch_pending
        print(json.dumps(dispatch_pending(max(1,min(a.limit,200))),indent=2))
    elif a.command=='pair-plan':
        if not a.file:p.error('--file is required')
        here=local_status();there=remote_call('status',{});plan={'source':here,'destination':there,'source_url':origin(target()),'destination_url':origin(there['workspace'])}
        value={'plan':plan,'sha256':digest(plan)};Path(a.file).write_text(json.dumps(value,indent=2),encoding='utf-8');print('Review file:',a.file,'| SHA256:',value['sha256'])
    else:
        if not a.file or not a.confirm:p.error('--file and --confirm are required')
        value=json.loads(Path(a.file).read_text(encoding='utf-8-sig'));plan=value['plan']
        if value['sha256']!=digest(plan) or a.confirm!=value['sha256']:raise SystemExit('Review digest mismatch.')
        here=local_status();there=remote_call('status',{})
        if here!=plan['source'] or there!=plan['destination'] or origin(target())!=plan['source_url'] or origin(there['workspace'])!=plan['destination_url']:raise SystemExit('The reviewed connection or identity changed. Create a new plan.')
        if here['workspace']==there['workspace'] or here['instance']==there['instance']:raise SystemExit('Independent database identities are required.')
        row=db.session.get(IntercompanyPeer,there['workspace'])
        if row and row.instance_id!=there['instance']:raise SystemExit('Existing peer mapping differs. No overwrite is permitted.')
        remote_call('pair',{'destination_instance':there['instance'],'source_instance':here['instance']})
        if not row:db.session.add(IntercompanyPeer(workspace=there['workspace'],instance_id=there['instance']));db.session.commit()
        print(json.dumps(verify_pair(),indent=2))
