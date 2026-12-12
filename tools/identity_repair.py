"""Administrator-reviewed Life identity retirement; no automatic account merging."""
import argparse
import json
import os
from pathlib import Path
import sys


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='command',required=True)
    for name in ('status','plan'):
        cmd=sub.add_parser(name)
        cmd.add_argument('--admin-id',required=True)
        group=cmd.add_mutually_exclusive_group(required=True)
        group.add_argument('--user-id',action='append')
        group.add_argument('--all',action='store_true',help='Discover all stale bindings using bounded, authenticated pages')
        if name=='plan':
            cmd.add_argument('--retire-life-id',action='append',help='Exact reviewed local actors; optional only with --all')
            cmd.add_argument('--reason',required=True)
            cmd.add_argument('--file',required=True)
    cmd=sub.add_parser('apply')
    cmd.add_argument('--file',required=True)
    cmd.add_argument('--confirm',required=True)
    cmd.add_argument('--approve-retirement',action='store_true',required=True,
        help='Explicitly approve retirement, retaining historical actors/grants without inheriting them.')
    args=parser.parse_args()
    try:
        from apex_runtime.application import create_application
        from apex_runtime.identity_repair import inspect_status, discover_all, create_plan, apply_plan, IdentityConflict
        app=create_application({name:{'INTERCOMPANY_AUTODELIVER':False} for name in ('healthcare','life')})
        with app.applications['healthcare'].app_context():
            if args.command=='status' and args.all:
                result=discover_all(args.admin_id)
            elif args.command=='status':
                _,status=inspect_status(args.admin_id,args.user_id)
                # Avoid echoing exact private email addresses to terminal output.
                result={'candidates':status['candidates'], 'shared_users':[{k:v for k,v in row.items() if k!='email'} for row in status['snapshot']['source']['users']],
                    'life_accounts':[{k:v for k,v in row.items() if k not in ('email','evidence')} for row in status['snapshot']['life_accounts']],
                    'retained_historical_references':status['snapshot']['retained_historical_references'],
                    'blocking_evidence':{'linked_order_actors':status['snapshot']['unresolved_order_actors'],
                        'existing_user_integration_mappings':status['snapshot']['existing_user_integration_mappings'],
                        'healthcare_pending_business_events':status['snapshot']['source']['pending_business_events'],
                        'life_pending_business_events':status['snapshot']['pending_business_events']},
                    'message':'Read-only business/account review. No mapping changed.'}
            elif args.command=='plan':
                if args.all:
                    discovery=discover_all(args.admin_id)
                    user_ids=discovery['candidate_shared_ids']; retire_ids=discovery['candidate_life_ids']
                    if args.retire_life_id and sorted(map(int,args.retire_life_id))!=retire_ids:
                        raise IdentityConflict('Explicit retire IDs differ from current global candidates. Run status --all.')
                    if not retire_ids: raise IdentityConflict('No eligible stale binding candidates found. Review manual issues using status --all.')
                else:
                    user_ids=args.user_id; retire_ids=args.retire_life_id
                    if not retire_ids: raise IdentityConflict('Specify the exact --retire-life-id values reviewed in status.')
                bundle=create_plan(args.admin_id,user_ids,retire_ids,args.reason)
                path=Path(args.file).resolve()
                if any(part.lower() in ('static','templates','resources','uploads') for part in path.parts):
                    raise IdentityConflict('Save the private review outside web-accessible application assets.')
                fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
                with os.fdopen(fd,'w',encoding='utf-8') as f:
                    json.dump(bundle,f,indent=2);f.write('\n')
                result={'review_file':str(path),'sha256':bundle['sha256'],'operation_key':bundle['plan']['operation_key'],'changes':bundle['plan']['changes'],
                    'retained_historical_references':bundle['plan']['snapshot']['retained_historical_references'],
                    'manual_review':discovery['manual_review'] if args.all else [],
                    'message':'Historical Life account IDs, permissions and business records will be retained; old logins are disabled and current users must receive newly reviewed grants. No repair applied.'}
            else:
                path=Path(args.file)
                if path.stat().st_size>1024*1024: raise IdentityConflict('Review file is too large.')
                result=apply_plan(json.loads(path.read_text(encoding='utf-8-sig')),args.confirm,approve_retirement=args.approve_retirement)
        print(json.dumps(result,indent=2));return 0
    except Exception as exc:
        from apex_runtime.identity_binding import IdentityConflict
        safe=isinstance(exc,(IdentityConflict,FileNotFoundError,FileExistsError)) or type(exc).__name__ in ('RemoteError','PairingError')
        print(json.dumps({'ok':False,'message':str(exc)[:1000] if safe else 'Identity repair could not complete. Inspect application logs and migration readiness. If apply was interrupted, retry the exact review file and digest; no unreviewed repair is permitted.'},indent=2),file=sys.stderr)
        return 2

if __name__=='__main__':
    raise SystemExit(main())
